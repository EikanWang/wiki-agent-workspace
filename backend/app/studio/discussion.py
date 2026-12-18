"""The Designer's agent discussion: a conversation with one of the app's agents about the workflow open in a
Designer (a root workflow or a child opened with Edit child), which designs it from the author's plain words or
changes any part of it — data, Agents, actions, control flow, Waits, the End — and the project Agents it uses.

- **A standard agent discussion.** Every message is the author's explicit send, answered by the agent, model and
  reasoning level they choose for it (`model_choice` {provider, model, variant}, as in every other discussion of the
  app; none: what the discussion used last, else the app's default agent). The turn is an ordinary job of the app's
  agent runner (`jobs.enqueue_turn`) in a session of that agent (`SessionService.session_for_model`: the same session
  while the choice stays, a new one when it changes), streamed, cancelled and retried like any discussion's. Only the
  agents the app enables and finds available answer (`/bootstrap`); `[workflows] live_models` does not gate a
  discussion, it gates live workflow runs — the Agents a design creates bind a live Model only when it allows that
  agent (`live_for`), else the project's local test Model.
- **What the agent gets, and what it may do.** The turn runs in this discussion's own empty scratch folder under
  `<state dir>/workflow-sandbox/discussions/` (Codex and Antigravity in their read-only modes; OpenCode keeps its own
  configured permissions, `hostcli.behaviour`; a permission it asks for is relayed as in any discussion). What Studio
  sends is the prompt with the inputs of the message in their order (`items`: documents in full in the prompt, images
  as the CLI's image attachments, written for the turn under `<state dir>/workflow-sandbox/discussion-inputs/` and
  removed after it; kept in the store's `blob` table with the message): the conversation so far (kept in the store, so a follow-up, a
  reload, a restart or another agent continues it), the working copy, the selection, the project's Agents (names, instructions, ports) and the
  capabilities of the release. What the CLI itself may do beyond answering (its own tools, files outside that folder,
  the network) is that CLI's own behaviour under its configuration on this host: Studio offers it no tool, but does
  not sandbox it.
- **Discuss / propose.** A `discuss` turn answers in prose and asks about what is unclear. A `propose` turn returns
  a design: the whole workflow body (schema 4, its Agent nodes naming project Agents by name, `agent:<Name>`) and the
  Agents to create or change. The server realises it in a transaction it rolls back (the Agents made, the handlers
  resolved, the whole graph validated with the release's own validator) and, while it has errors, asks the agent
  again with them (at most `REPAIRS` times). The proposal keeps the base it was made from, the diff, the diagnostics,
  the callers of this workflow whose call no longer fits, and the other workflows that use a changed Agent.
- **Apply.** Only the author applies a proposal (`apply`): refused when the working copy changed since
  (`stale_proposal`), when an Agent the design names is not what it was at the preview (a newer revision, or an
  Agent of that name made since: `stale_revision`) or when it has errors. The new and changed Agents are frozen at
  once as new revisions of the project (never an edit of a frozen one; an Undo of the graph does not remove them)
  and the resolved body is returned for the Designer to put into its working copy as one undoable change; it is
  kept with the proposal, so applying it again on the same base returns the same body and freezes nothing more (a
  lost reply or a failed refresh is recovered). Nothing is saved, frozen or run for the workflow itself.

The conversations are the store's `copilot_thread` / `copilot_message` rows (schema 9, names kept from it): a turn's
agent, model, reasoning level, session and jobs are in the messages' `meta`, so the v9 tables serve unchanged.
"""

from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import logging
import re
import time
import uuid
from pathlib import Path
from typing import Any

from ..workflows.native import grammar
from . import quickagent, release, service
from .service import bad, conflict, definition, loads, missing, rejected

log = logging.getLogger(__name__)

MODES = ("discuss", "propose")
TEXT_LIMIT = 8000
TARGETS = 40  # nodes and data a message can be about together
HISTORY = 24  # earlier messages in a prompt
REPAIRS = 2  # how often an invalid design is sent back with its diagnostics
AGENT_LIMIT = 12
TIMEOUT = 600.0
# this process: a pending answer records the process that answers it (meta "process"); one of another process, or
# of a version that recorded none, was interrupted (a restart). Being in the row itself, a read never takes a pending
# answer of this process for interrupted, however its snapshot falls around the turn's end.
PROCESS = uuid.uuid4().hex
# the attempts (meta "attempt", one per pending write) of this process whose result could not be recorded at all
# (the reply and then the failure both failed to write): interrupted, though of this process, so they can be retried
LOST: set[str] = set()
# the answers whose turn runs now in this process (their image files are in use: kept by `clean_inputs`)
RUNNING: set[str] = set()
ANSWERER = "copilot"  # the stored role of the agent's messages (the v9 table's value)
FEATURE = "studio"  # agent_prefs feature of the discussion's turns


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


class Cancelled(Exception):
    """The author cancelled the turn's job."""


# --------------------------------------------------------------------------- the agents
def live_for(ctx: Any, provider: str | None, model: str | None) -> dict[str, Any] | None:
    """The live Model {provider, model} the Agents a design creates may bind (this host runs live workflow calls
    with that agent), else None (they bind the project's local test Model)."""
    from .impls import hostcli

    if not provider or hostcli.problems({"provider": provider}, ""):
        return None
    return {"provider": provider, "model": model or ""}


def _live_reason(provider: str | None) -> str | None:
    from .impls import hostcli

    if not provider:
        return "no agent is known for this proposal"
    probs = hostcli.problems({"provider": provider}, "")
    return probs[0]["message"] if probs else None


def _proposal_agent(p: dict[str, Any], meta: dict[str, Any], t) -> dict[str, Any] | None:
    """The agent and model that made a proposal (its new Agents may answer with them live): kept with the proposal;
    an earlier one's is its live Model, else the answer's choice, else (v9) the thread's agent."""
    for x in (p.get("agent"), p.get("live"), meta.get("choice")):
        if isinstance(x, dict) and x.get("provider"):
            return {"provider": x["provider"], "model": x.get("model") or ""}
    if t is not None and t["provider"]:
        return {"provider": t["provider"], "model": t["model"] or ""}
    return None


def _proposal_view(p: dict[str, Any] | None, meta: dict[str, Any], t) -> dict[str, Any] | None:
    """A proposal as the author sees it now: `agent` made it, `live` is whether its new Agents can answer with that
    agent live on this host *now* (the host's live setting can change at any time; Apply checks it again)."""
    if not p:
        return p
    agent = _proposal_agent(p, meta, t)
    live = live_for(None, agent["provider"], agent["model"]) if agent else None
    agents = [{**a, "live": bool(live)} if a.get("change") == "new" else a for a in p.get("agents") or []]
    return {**p, "agents": agents, "agent": agent, "live": live,
            "liveReason": None if live else _live_reason((agent or {}).get("provider"))}


async def options(ctx: Any) -> dict[str, Any]:
    """The agents a discussion can choose (the app's enabled agents and whether each is available now), the app's
    default, and whether designed Agents of each may bind a live Model (live workflow runs on this host)."""
    from .impls import hostcli

    out = []
    names = list((getattr(ctx.providers, "adapters", None) or {}).keys()) if ctx.providers is not None else []
    for name in names:
        try:
            caps = await ctx.providers.capabilities(name)
            ok, why = bool(caps.available), caps.error
        except Exception as exc:  # noqa: BLE001 - a provider that cannot say is unavailable
            ok, why = False, str(exc)
        out.append({"name": name, "available": ok, "reason": None if ok else (why or f"{name} is unavailable"),
                    "behaviour": hostcli.behaviour(name), "liveAgents": live_for(ctx, name, None) is not None,
                    "images": ok and _takes_images(caps)})
    dflt = ctx.providers.default_provider() if ctx.providers is not None else None
    live = hostcli.live_on(ctx)
    return {"providers": out, "default": dflt, "liveRuns": live,
            "liveReason": None if live else ("live workflow runs are off on this host ([workflows] live_models = "
                                             "false): the Agents a design creates use the project's local test Model")}


# --------------------------------------------------------------------------- threads and messages
def _thread(db, actor: str, thread_id: str, cap: str = "read"):
    row = db.execute("SELECT * FROM copilot_thread WHERE thread_id=?", (thread_id,)).fetchone()
    if row is None:
        raise missing("discussion not found")
    service.require_cap(db, actor, row["project_id"], cap)
    from . import access
    access.require_visible(db, actor, row["project_id"], row["def_id"])
    return row


def _targets(x: Any) -> list[str]:
    """The selection a message is about: several node paths or data:<id> are kept one per line in `target`."""
    if isinstance(x, list):
        return [str(t) for t in x if t]
    return [t for t in x.split("\n") if t] if isinstance(x, str) else []


def _selection(target: Any, targets: Any) -> str | None:
    """A message's `target` (one node path or data:<id>) or `targets` (several selected together), kept one per line."""
    if target is not None and not (isinstance(target, str) and 0 < len(target) <= 300 and "\n" not in target):
        raise bad("target is a node path or data:<id>", location="target")
    if targets is None:
        return target
    if target is not None:
        raise bad("give target or targets, not both", location="targets")
    if not (isinstance(targets, list) and len(targets) <= TARGETS
            and all(isinstance(x, str) and 0 < len(x) <= 300 and "\n" not in x for x in targets)):
        raise bad(f"targets lists at most {TARGETS} node paths or data:<id>", location="targets")
    return "\n".join(dict.fromkeys(targets)) or None


def _items(raw: Any) -> list[dict[str, Any]]:
    """The inputs that come with a message (`items`: [{name, mediaType, text}] documents and [{name, mediaType,
    data_url}] images, in the author's order), decoded and checked by `mixed_inputs.parse_items` before anything is
    stored: [{name, mediaType, text}] / [{name, mediaType, data: bytes}]."""
    if raw is None:
        return []
    from .mixed_inputs import parse_items

    return parse_items(raw)


def _takes_images(caps: Any) -> bool:
    """Whether a turn of this agent receives the message's images: OpenCode's server mode sends the prompt text only."""
    return not (caps.provider == "opencode" and caps.mode == "server")


def _store_items(db, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep a message's inputs in the store's content-addressed `blob` table, in the transaction that adds the message
    (a rolled-back message leaves nothing; removing or resetting the store removes them): their records for its meta."""
    out = []
    for it in items:
        image = "data" in it
        data = bytes(it["data"]) if image else str(it["text"]).encode("utf-8")
        name = re.sub(r"[\x00-\x1f\x7f]", " ", str(it["name"])).strip()  # (one line in the prompt and the view)
        out.append({"name": name, "mediaType": str(it["mediaType"]), "kind": "image" if image else "text",
                    "digest": service.put_blob(db, data), "size": len(data)})
    return out


def _item_records(row) -> list[dict[str, Any]]:
    return [i for i in (loads(row["meta"]) or {}).get("items") or [] if isinstance(i, dict)]


def _load_items(db, row) -> list[dict[str, Any]]:
    """The inputs of the author's message `row` with their content, in order. One that is no longer stored (or no
    longer matches its digest) refuses the turn: an input is never left out silently."""
    out = []
    for n, i in enumerate(_item_records(row), 1):
        b = db.execute("SELECT bytes FROM blob WHERE digest=? AND size=?", (i.get("digest"), i.get("size"))).fetchone()
        data = bytes(b[0]) if b is not None else None
        if data is None or hashlib.sha256(data).hexdigest() != i.get("digest"):
            raise conflict(f"input {n} of this message ({i.get('name')}) is no longer stored: send the message again",
                           "input_missing", input=n)
        out.append({**i, "data": data} if i.get("kind") == "image" else {**i, "text": data.decode("utf-8")})
    return out


IMAGE_EXT = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp", "image/gif": ".gif"}


def _marker(n: int, text: str, digest: str) -> str:
    """The marker around document input `n` in the prompt: one its own text does not hold."""
    tag, salt = f"INPUT {n} {digest[:8]}", 0
    while tag in text:
        salt += 1
        tag = f"INPUT {n} {hashlib.sha256(f'{salt}:{digest}'.encode()).hexdigest()[:8]}"
    return tag


def _input_file(n: int, item: dict[str, Any]) -> str:
    """The file name an image input is attached to the turn as: its position, then its own name (made safe)."""

    ext = IMAGE_EXT.get(item["mediaType"]) or Path(item["name"]).suffix.lower()[:8] or ".img"
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(item["name"]).stem).strip("._")[:60] or "image"
    return f"{n:02d}-{stem}{ext}"


def _inputs_dir(ctx: Any, msg_id: str) -> Path:
    """Where the image inputs of the turn answering `msg_id` are written for the CLI while it runs (removed after)."""
    return Path(ctx.settings.state_dir) / "workflow-sandbox" / "discussion-inputs" / msg_id


def _remove(path: Path, what: str) -> bool | None:
    """Remove a file or folder of a turn's image files: True when removed, False when it was not there (or went
    meanwhile), None when some of it could not be removed (logged with what and why; the rest is removed)."""
    import shutil
    import sys

    failed: list[tuple[str, BaseException]] = []

    def keep(exc: BaseException, at: Any) -> None:
        if not isinstance(exc, FileNotFoundError):
            failed.append((str(at), exc))
    try:
        if path.is_dir() and not path.is_symlink():
            if sys.version_info >= (3, 12):
                shutil.rmtree(path, onexc=lambda _f, at, exc: keep(exc, at))
            else:  # pragma: no cover
                shutil.rmtree(path, onerror=lambda _f, at, info: keep(info[1], at))
        else:
            path.unlink()
    except FileNotFoundError:
        return False
    except OSError as exc:
        failed.append((str(path), exc))
    if failed:  # (one warning per removal: the first problems, then how many more)
        more = f" (and {len(failed) - 3} more)" if len(failed) > 3 else ""
        log.warning("studio discussions: %s not removed (%s): %s%s", what, path,
                    "; ".join(f"{at}: {exc.__class__.__name__}: {exc}" for at, exc in failed[:3]), more)
    if failed or path.exists() or path.is_symlink():
        return None
    return True


def _materialise(ctx: Any, msg_id: str, images: list[tuple[str, bytes]]) -> list[str]:
    import os

    d = _inputs_dir(ctx, msg_id)
    if _remove(d, "an earlier attempt's image files") is None:  # (never mixed with this attempt's)
        raise RuntimeError("the image files of an earlier attempt of this answer could not be removed: "
                           "see the server log, then send it again")
    if not images:
        return []
    d.mkdir(parents=True, mode=0o700)
    out = []
    for name, data in images:
        fd = os.open(d / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        out.append(str(d / name))
    return out


def _message_view(row, t=None) -> dict[str, Any]:
    meta = loads(row["meta"]) or {}
    tg = _targets(row["target"])
    out = {"message": row["msg_id"], "seq": row["seq"], "role": "author" if row["role"] == "author" else "agent",
           "mode": row["mode"], "text": row["text"], "target": tg[0] if len(tg) == 1 else None, "targets": tg,
           "status": row["status"], "error": row["error"], "meta": meta,
           "proposal": _proposal_view(loads(row["proposal"]), meta, t), "proposalStatus": row["proposal_status"]}
    if out["role"] == "author" and meta.get("items"):  # (their names and types only: the content stays in the store)
        out["items"] = [{"name": str(i.get("name") or ""), "mediaType": str(i.get("mediaType") or "")}
                        for i in meta["items"] if isinstance(i, dict)]
        out["meta"] = {k: v for k, v in meta.items() if k != "items"}
    if out["status"] == "pending" and not _live(meta):
        out |= {"status": "failed", "error": "the answer was interrupted (the server restarted): send it again"
                if meta.get("process") != PROCESS else "the answer could not be recorded: send it again"}
    # the fields every discussion of the app shows a message with (DiscussionPanel's MessageView)
    choice = meta.get("choice") or {}
    seen = (meta.get("attempts") or [{}])[-1].get("observed") or {}
    out |= {"id": row["msg_id"], "content": out["text"], "created_at": meta.get("at"),
            "job_id": meta.get("job") if out["status"] == "pending" else None, "session_id": meta.get("session"),
            "error_code": meta.get("errorCode") or ("FAILED" if out["status"] == "failed" else None),
            "error_message": out["error"], "choice": choice or None,
            # what the answer ran with (agent_prefs "studio"): the runner's record, else what it was asked to run with
            "agent_config": (meta.get("agent_config") or None) if out["role"] == "agent" else None,
            "turn_model": ({"model": seen.get("model") or choice.get("model"), "variant": seen.get("variant") or choice.get("variant"),
                            "reported": bool(seen.get("reported"))} if out["role"] == "agent" and (seen or choice) else None)}
    return out


def _last_choice(msgs: list[dict[str, Any]], t) -> dict[str, Any] | None:
    """The agent, model and reasoning level the discussion used last (an earlier thread: the provider, model and
    reasoning level it named)."""
    for m in reversed(msgs):
        if m["role"] == "agent" and m["meta"].get("choice"):
            c = m["meta"]["choice"]
            return {"provider": c.get("provider"), "model": c.get("model") or None, "variant": c.get("variant") or None,
                    "session": m["meta"].get("session")}
    if t["provider"]:
        return {"provider": t["provider"], "model": t["model"] or None, "variant": t["variant"] or None, "session": None}
    return None


def _title(title: str) -> str:
    return "Discussion · " + title.removeprefix("Copilot · ") if title.startswith("Copilot · ") else title  # (v9's)


def thread_view(db, actor: str, thread_id: str) -> dict[str, Any]:
    t = _thread(db, actor, thread_id)
    msgs = [_message_view(r, t) for r in db.execute("SELECT * FROM copilot_message WHERE thread_id=? ORDER BY seq",
                                                    (thread_id,))]
    last = _last_choice(msgs, t)
    return {"thread": t["thread_id"], "project": t["project_id"], "workflow": t["def_id"], "title": _title(t["title"]),
            "provider": (last or {}).get("provider"), "model": (last or {}).get("model"),
            "variant": (last or {}).get("variant"), "session": (last or {}).get("session"), "messages": msgs}


def list_threads(db, actor: str, def_id: str) -> dict[str, Any]:
    d = definition(db, def_id)
    service.require_cap(db, actor, d["project_id"], "read")
    from . import access
    access.require_visible(db, actor, d["project_id"], def_id)
    # (one query: each thread with its first author message's text and inputs)
    rows = db.execute("SELECT t.*, (SELECT count(*) FROM copilot_message m WHERE m.thread_id=t.thread_id) AS n, "
                      "f.text AS first_text, f.meta AS first_meta FROM copilot_thread t "
                      "LEFT JOIN copilot_message f ON f.msg_id=(SELECT msg_id FROM copilot_message m WHERE "
                      "m.thread_id=t.thread_id AND m.role='author' ORDER BY seq LIMIT 1) "
                      "WHERE t.def_id=? AND t.created_by=? ORDER BY t.updated_seq DESC", (def_id, actor))
    return {"workflow": def_id, "threads": [{"thread": r["thread_id"], "title": _title(r["title"]), "provider": r["provider"] or None,
                                             "model": r["model"] or None, "variant": r["variant"] or None, "messages": r["n"],
                                             "first": _first_words(r["first_text"], r["first_meta"])}
                                            for r in rows]}


def _first_words(text: str | None, meta: str | None) -> str:
    """What a discussion's list shows of its first message: its text, else (a message of inputs only) their names."""
    if text:
        return text
    items = (loads(meta) or {}).get("items") if meta else None
    return ", ".join(str(i["name"]) for i in items or [] if isinstance(i, dict) and i.get("name"))


def create_thread(db, actor: str, body: dict[str, Any]) -> dict[str, Any]:
    """A new discussion about the workflow `workflow`. Its agent is chosen per message (`add_turn`)."""
    def_id = body.get("workflow")
    d = definition(db, def_id) if isinstance(def_id, str) else None
    if d is None or d["kind"] != "workflow":
        raise bad("workflow names a workflow definition", location="workflow")
    service.require_cap(db, actor, d["project_id"], "edit")
    from . import access
    access.require_visible(db, actor, d["project_id"], def_id)

    def make():
        tid = "ct_" + service.new_id()[:14]
        seq = service.tick(db)
        db.execute("INSERT INTO copilot_thread(thread_id,project_id,def_id,title,provider,model,created_by,created_seq,"
                   "updated_seq) VALUES(?,?,?,?,?,?,?,?,?)",
                   (tid, d["project_id"], def_id, f"Discussion · {d['name']}", "", "", actor, seq, seq))
        return thread_view(db, actor, tid)
    return service.receipt(db, actor, "discussion.thread:" + def_id, body.get("requestId"), service.strip_key(body), make)


def _body_of(x: Any) -> dict[str, Any]:
    if x is None:
        return service.empty_body("workflow")
    if not isinstance(x, dict) or len(service.canonical(x)) > service.DRAFT_LIMIT:
        raise bad("workflow is the working copy's body (an object)", location="workflow")
    return {k: v for k, v in x.items() if k not in ("id", "revision", "title")}


def _live(meta: dict[str, Any]) -> bool:
    """Whether a pending answer is still being answered: by this process, in an attempt whose result is not lost."""
    return meta.get("process") == PROCESS and meta.get("attempt") not in LOST


def answering(db, project: str) -> bool:
    """Whether an agent is still answering a discussion of `project` (an interrupted or lost answer is not)."""
    return any(_live(loads(r[0]) or {}) for r in db.execute(
        "SELECT m.meta FROM copilot_thread t JOIN copilot_message m USING(thread_id) "
        "WHERE t.project_id=? AND m.status='pending'", (project,)))


def _busy(db, thread_id: str) -> bool:
    return any(_live(loads(r[0]) or {}) for r in db.execute(
        "SELECT meta FROM copilot_message WHERE thread_id=? AND status='pending'", (thread_id,)))


def check_turn(db, actor: str, thread_id: str, body: dict[str, Any]) -> dict[str, Any]:
    """Validate a message before an agent session is chosen for it: the thread (editable), the text, mode and target(s);
    the discussion's last choice (the default of `model_choice`). A replay of an earlier message (its requestId):
    {replay: its original response}."""
    t = _thread(db, actor, thread_id, "edit")
    text, mode = body.get("text"), body.get("mode", "discuss")
    target = body.get("target")
    if mode not in MODES:
        raise bad("mode is discuss or propose", location="mode")
    items = _items(body.get("items"))
    if not isinstance(text, str) or not text.strip():
        if mode == "discuss" and not items:
            raise bad("write a message", location="text")
    elif len(text) > TEXT_LIMIT:
        raise bad(f"a message has at most {TEXT_LIMIT} characters", location="text")
    _selection(target, body.get("targets"))
    base = _body_of(body.get("workflow"))
    replay = _replay(db, actor, thread_id, body, base, items)
    if replay is not None:
        return {"replay": replay}
    if _busy(db, thread_id):
        raise conflict("the agent is still answering the last message", "discussion_busy")
    msgs = [_message_view(r, t) for r in db.execute("SELECT * FROM copilot_message WHERE thread_id=? ORDER BY seq",
                                                    (thread_id,))]
    return {"last": _last_choice(msgs, t), "items": items, "images": any("data" in i for i in items)}


def add_turn(db, actor: str, thread_id: str, body: dict[str, Any], choice: dict[str, Any],
             items: list[dict[str, Any]] | None = None, attempt: str | None = None) -> dict[str, Any]:
    """The author's message and the agent's pending answer. `workflow` is the working copy the author looks at (the
    base of a proposal), `target` the selected node path or `data:<id>`, or `targets` several of them selected
    together (none: the whole workflow); `choice` is the agent, model, reasoning level and session that answer
    (chosen by the route); `items` the message's inputs as `check_turn` decoded them (none: decoded here). The
    pending answer is this process's (`PROCESS`), its `attempt` the id `answer` is given (none: a new one)."""
    t = _thread(db, actor, thread_id, "edit")
    text, mode = body.get("text"), body.get("mode", "discuss")
    target = _selection(body.get("target"), body.get("targets"))
    text = text.strip() if isinstance(text, str) else ""
    base = _body_of(body.get("workflow"))
    items = _items(body.get("items")) if items is None else items

    def make():
        if _busy(db, thread_id):
            raise conflict("the agent is still answering the last message", "discussion_busy")
        n = db.execute("SELECT coalesce(max(seq),0) FROM copilot_message WHERE thread_id=?", (thread_id,)).fetchone()[0]
        seq = service.tick(db)
        ids = []
        pick = {k: choice.get(k) for k in ("provider", "model", "variant")}
        for i, (role, txt, status) in enumerate((("author", text, "done"), (ANSWERER, "", "pending"))):
            mid = "cm_" + service.new_id()[:14]
            meta = {"at": _now_iso(), "choice": pick}
            if role == "author" and items:
                meta["items"] = _store_items(db, items)
            if role == ANSWERER:
                meta |= {"base": base, "session": choice.get("session"), **_agent_meta(choice), "process": PROCESS,
                         "attempt": attempt or uuid.uuid4().hex}
            db.execute("INSERT INTO copilot_message(msg_id,thread_id,seq,role,mode,text,target,status,meta,created_seq) "
                       "VALUES(?,?,?,?,?,?,?,?,?,?)", (mid, thread_id, n + 1 + i, role, mode, txt, target, status,
                                                       service.canonical(meta), seq))
            ids.append(mid)
        db.execute("UPDATE copilot_thread SET updated_seq=?, provider=?, model=?, variant=? WHERE thread_id=?",
                   (seq, pick["provider"] or "", pick["model"] or "", pick.get("variant") or "", thread_id))
        return {"thread": t["thread_id"], "author": ids[0], "answer": ids[1]}
    # (the receipt keeps the inputs' digests, not their content)
    return service.receipt(db, actor, "discussion.turn:" + thread_id, body.get("requestId"),
                           _turn_request(body, base, items), make)


def _turn_request(body: dict[str, Any], base: Any, items: list[dict[str, Any]]) -> dict[str, Any]:
    """What a message's receipt compares a replay with: the request, its working copy and inputs by digest. A
    message without inputs is compared as before they existed (no `items`), so receipts kept by earlier versions
    still match their replays."""
    out = {k: v for k, v in service.strip_key(body).items() if k != "items"} | {"workflow": service.digest_of(base)}
    if items:
        out["items"] = [[i["name"], i["mediaType"],
                         hashlib.sha256(i["data"] if "data" in i else str(i["text"]).encode()).hexdigest()] for i in items]
    return out


def _replay(db, actor: str, thread_id: str, body: dict[str, Any], base: Any,
            items: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The response of an earlier message of this actor with the same requestId (`replayed`: true; the same request
    only, another one under that key is `request_conflict`), else None: before the discussion is found busy or an
    agent is chosen, so that a replay while the original's answer is still pending gets the original response."""
    key = body.get("requestId")
    if key is None:
        return None
    if not (isinstance(key, str) and service.REQUEST_KEY.fullmatch(key)):
        raise bad("requestId must be 1-80 safe characters", location="requestId")
    row = db.execute("SELECT digest,response FROM request_receipt WHERE actor=? AND scope=? AND request_key=?",
                     (actor, "discussion.turn:" + thread_id, key)).fetchone()
    if row is None:
        return None
    if row["digest"] != service.digest_of(_turn_request(body, base, items)):
        raise conflict("requestId already used with another request", "request_conflict")
    return dict(json.loads(row["response"]), replayed=True)


def _agent_meta(choice: dict[str, Any]) -> dict[str, Any]:
    """The agent configuration of an answer kept in its meta: the action's own choice and the resolved one."""
    out: dict[str, Any] = {}
    if isinstance(choice.get("agent"), dict):
        out["agent_config"] = choice["agent"]
    if choice.get("action"):
        out["agent_action"] = choice["action"]
    return out


def _failed(db, actor: str, msg_id: str):
    row = db.execute("SELECT * FROM copilot_message WHERE msg_id=?", (msg_id,)).fetchone()
    if row is None or row["role"] == "author":
        raise missing("discussion message not found")
    t = _thread(db, actor, row["thread_id"], "edit")
    if _message_view(row)["status"] != "failed":
        raise conflict("only an answer that failed is asked again", "not_failed")
    if _busy(db, row["thread_id"]):
        raise conflict("the agent is still answering the last message", "discussion_busy")
    return row, t


def check_retry(db, actor: str, msg_id: str) -> dict[str, Any]:
    """Validate a retry; the default of its `model_choice`: what the failed answer was asked with."""
    row, t = _failed(db, actor, msg_id)
    q = db.execute("SELECT * FROM copilot_message WHERE thread_id=? AND seq=?", (row["thread_id"], row["seq"] - 1)).fetchone()
    # (its inputs are sent again: one no longer stored refuses the retry before anything is asked)
    images = any(i.get("kind") == "image" for i in _load_items(db, q)) if q is not None and q["role"] == "author" else False
    meta = loads(row["meta"]) or {}
    c = meta.get("choice")
    ran = meta.get("agent_config")
    # the instructions it was asked with (its receipt: "" when none applied), for an answer that recorded them
    said = {"instructions": ran.get("instructions") or ""} if isinstance(ran, dict) else {}
    if c and c.get("provider"):
        return {"last": {**c, "session": meta.get("session"), "action": meta.get("agent_action") or {}, **said},
                "images": images}
    msgs = [_message_view(r) for r in db.execute("SELECT * FROM copilot_message WHERE thread_id=? ORDER BY seq",
                                                 (row["thread_id"],))]
    return {"last": _last_choice(msgs, t), "images": images}


def retry_turn(db, actor: str, msg_id: str, choice: dict[str, Any], attempt: str | None = None) -> dict[str, Any]:
    """Answer a failed message again (the same question and base), with `choice` (the author may pick another agent,
    model or reasoning level), by this process (`PROCESS`) in a new `attempt` (none given: a new id)."""
    row, _ = _failed(db, actor, msg_id)
    pick = {k: choice.get(k) for k in ("provider", "model", "variant")}
    meta = {k: v for k, v in (loads(row["meta"]) or {}).items() if k in ("base",)}
    meta |= {"at": _now_iso(), "choice": pick, "session": choice.get("session"), **_agent_meta(choice), "process": PROCESS,
             "attempt": attempt or uuid.uuid4().hex}
    db.execute("UPDATE copilot_message SET status='pending', text='', error=NULL, proposal=NULL, proposal_status=NULL, "
               "meta=? WHERE msg_id=?", (service.canonical(meta), msg_id))
    db.execute("UPDATE copilot_thread SET updated_seq=?, provider=?, model=?, variant=? WHERE thread_id=?",
               (service.tick(db), pick["provider"] or "", pick["model"] or "", pick.get("variant") or "", row["thread_id"]))
    return {"thread": row["thread_id"], "answer": msg_id}


def _finish(db, msg_id: str, status: str, text: str, error: str | None, proposal: Any, meta: dict[str, Any]) -> None:
    row = db.execute("SELECT meta, thread_id FROM copilot_message WHERE msg_id=?", (msg_id,)).fetchone()
    if row is None:
        return
    m = dict(loads(row["meta"]) or {}, **meta)
    m.pop("job", None)
    m.pop("process", None)
    m.pop("attempt", None)
    db.execute("UPDATE copilot_message SET status=?, text=?, error=?, proposal=?, proposal_status=?, meta=? WHERE msg_id=?",
               (status, text, error, service.canonical(proposal) if proposal is not None else None,
                "open" if proposal is not None else None, service.canonical(m), msg_id))
    db.execute("UPDATE copilot_thread SET updated_seq=? WHERE thread_id=?", (service.tick(db), row["thread_id"]))


def _note(db, msg_id: str, meta: dict[str, Any]) -> None:
    db.execute("UPDATE copilot_message SET meta=json_patch(meta, json(?)) WHERE msg_id=? AND status='pending'",
               (service.canonical(meta), msg_id))


# --------------------------------------------------------------------------- the prompt
GUIDE_INTRO = """You help the author design a workflow in Agent Studio's Designer. The author describes in their own words what they want an
automated workflow to do. They need not know any of Studio's terms (nodes, ports, handlers, data, JSON): never ask
them for those. You translate their words into a design that works, discuss what is ambiguous in plain language, and
remember what they told you earlier in this conversation (it is below).

"""

# what a workflow can do (shared with the Project Agent, planner.py)
LIMITS = """What a workflow here can and cannot do — say so plainly whenever it matters:
- It runs Agents. Each Agent is one model call with written instructions. It sees only the data the workflow passes
  it and answers with typed outputs. Agents have NO tools: they cannot search, browse, open files, read a document
  store or a repository, or remember earlier runs. Whatever they need (documents, excerpts, page texts, a ticket) must be an
  input of the workflow that the person running it pastes in. Never say that the workflow finds, searches or
  retrieves anything itself; when the author asks for that, explain that the documents are supplied as an input
  when the workflow is run, and design that input.
- It can run the deterministic actions of this host (listed below with what they read, write and change), route on
  an Agent's yes/no output (a Branch), repeat a few steps until a check passes (one Loop with a maximum number of
  rounds), wait for a person (an approval or a question), call another workflow of the project, and return its
  result (one End).
- It never runs by itself: the author reviews what you propose, applies it to the draft, then freezes and runs it.
"""
GUIDE = GUIDE_INTRO + LIMITS

DISCUSS = """MODE: discuss. Talk with the author; do not produce a design. Answer their message, point out what is
unclear, impossible (see the limits above) or missing, and ask at most 3 short, plain questions. When their request is
clear enough to design, say what you would build and set "ready" to true.
Answer with exactly one JSON object and nothing else:
{"reply": "<your answer in plain language: no JSON, no Studio jargon>", "questions": ["<an open question>"],
 "ready": true|false}
"""

# the node kind that joins the cases of a Branch into one value (named as the grammar names it)
PICK = next(k for k, keys in grammar.NODE_KEYS.items() if "cases" in keys and "branch" in keys)

PROPOSE_HEAD = """MODE: propose. Produce the design now: the complete workflow as it must be after this change (never a
fragment), and every Agent it needs. Where something is still unclear, make a sensible assumption and list it.
Answer with exactly one JSON object and nothing else:
{"reply": "<what you designed in plain language: the steps, who checks what, what happens when a check fails, what
  the author gets back, what they must supply when running it>",
 "assumptions": ["<an assumption you made>"],
 "design": {"agents": [<Agent>...], "workflow": <Workflow>}}
Only when there is nothing you can design at all, answer {"reply": "...", "questions": ["..."]} without "design".
Everything "reply" says the workflow does must be in the design: do not promise a revision, a retry, a check or an
approval the graph does not contain, and do not add one the author did not ask for.

"""

# how to write Agents and the graph (shared with the Project Agent, planner.py; %(pick)s is PICK)
GRAMMAR = """<Agent>: an Agent to create, or a project Agent to change (same name):
  {"name": "<1-80 letters, digits, spaces>", "instructions": "<what it does, as you would brief a colleague>",
   "interface": {"inputs": {"<port>": "<Type>"}, "outputs": {"<port>": "<Type>"},
                 "outcomes": {"<outcome>": ["<output port written by it>"]}}}
  List only Agents you create or change; a project Agent used as it is needs no entry. For a change you may leave
  out "interface" (it stays). Ports and outcomes are identifiers (letters, digits, _). An optional input port is
  {"type": "<Type>", "required": false}: it may be left unbound or read data that is not there on every path, but it
  never receives a value a later step produces (see Loops).
  A checking Agent reports its result as data the workflow can route on: a Boolean output (e.g. "ok") and a Text
  output with what is wrong.

<Workflow>: the native graph, schema 4:
  {"schemaVersion": 4, "registry": "studio@1", "entry": "<first node id>", "returns": ["completed"],
   "data": {"<data id>": {"type": "<Type>", "input": "<run input name>"} | {"type": "<Type>"} | {"type": "<Type>", "literal": <value>}},
   "nodes": {"<node id>": <node>}}
  Every data record has exactly one producer: a run input ("input"), a literal, or one output port of one node.
  A node reads only data produced before it on every path that reaches it (a run input, a literal, an earlier
  step). Node ids and data ids are identifiers. Every node writes at least one output; there is exactly one End, and
  every outcome of every node is routed.
  Nodes:
    agent    {"kind": "agent", "handler": "agent:<Agent name>", "in": {"<input port>": "<data id>"},
              "out": {"<output port>": "<data id>"}, "next": {"<outcome>": {"node": "<node id>"}}}
             in/out/next use exactly the Agent's ports and outcomes. "agent:<Name>" is the Agent's latest revision
             (its new one when you change it); "agent:<Name>@r<N>" pins revision N: keep such a pin as it is unless
             the author asks to move that step to the newer Agent.
    task     {"kind": "task", "handler": "<an action below>", "in": {...}, "out": {...}, "next": {"<outcome>": {"node": "<id>"}}}
             a deterministic action (no model): exactly its input ports (an optional one may be left out), its
             output ports and every outcome. "effect" says what it does beyond computing: "none" (computes only),
             "read", or "write" (changes something: use one only when the author asks for that action, and put an
             approval before it when they want a person to decide). An input with a "grant" accepts only the output
             that issues that grant (an approval's decision), never an ordinary value.
    wait     {"kind": "wait", "handler": "<a wait below>", "in": {...}, "out": {...}, "next": {"<outcome>": {"node": "<id>"}}}
             pauses the run for a person; route every outcome (also "timeout").
    end      {"kind": "end", "handler": "<an End below>", "in": {"<port>": "<data id>"}, "out": {"<port>": "<data id>"}}
             core.project@1 returns any ports: each "out" port returns the "in" port of the same name, so in and
             out have the same port names, out to new data ids of the same types. The End reads only data that is
             there on every path reaching it.
    decision {"kind": "decision", "op": "eq|ne|lt|lte|gt|gte", "in": {"left": "<data id>", "right": "<data id>"},
              "out": {"value": "<Boolean data id>"}, "next": {"done": {"node": "<id>"}}}   (compares two values)
    branch   {"kind": "branch", "in": {"selector": "<Boolean data id>"}, "out": {"selected": "<Text data id>"},
              "next": {"true": {"node": "<id>"}, "false": {"node": "<id>"}}}
    %(pick)s    {"kind": "%(pick)s", "branch": "<the Branch it joins>", "cases": {"true": {"<port>": "<data id>"},
              "false": {"<port>": "<data id>"}}, "out": {"<port>": "<new data id>"}, "next": {"done": {"node": "<id>"}}}
             joins the two cases of one Branch: each port takes the value of the case that ran. Reach it only from
             that Branch's cases. Use it so that the End gets one value however the Branch went.
    workflowAgent {"kind": "workflowAgent", "workflow": {"id": "<definition>", "revision": <n>}, "in": {...},
              "out": {...}, "next": {"completed": {"node": "<id>"}}}   (a call of a callable workflow below)
    loop     {"kind": "loop", "entry": "<body node>", "maxIterations": <2-10>, "iteration": "<body data id of type Iteration>",
              "slots": {"<slot>": {"initial": "<outer data id>", "current": "<body data id>",
                                   "feedback": {"<repeat target>": "<body data id>"}}},
              "data": {<the body's own data>}, "nodes": {<the body's nodes>},
              "publish": {"<exit>": {"<result port>": "<body data id>"}, "budget_exhausted": {<the same ports>}},
              "out": {"<result port>": "<outer data id>", "reason": "<outer ExitReason data id>"},
              "next": {"<exit>": "<outer node id>", "budget_exhausted": "<outer node id>"}}

Routing is deterministic: the workflow decides from the data, never by asking another model to combine results.
- One check: a Branch on the checker's Boolean.
- Several checks that must all pass: run every checker, then a Branch on the first one's Boolean whose "true" case
  goes to a Branch on the next one's, and so on; any "false" is a failure. Never add an Agent to compute "all passed".
- On a failure, do what the author asked: when they want the problems back, route the failure to the End with what
  the checker said (a %(pick)s gives the End one value per case); revise and check again only when they ask for it.
- A choice by a person: an approval wait ("approved" / "refused" / "timeout" each routed).

Loops (only when the author wants steps repeated, e.g. "revise until it passes", "at most 3 rounds"):
- One Loop at the top level holds every step except the End; the workflow's entry is the Loop and it routes to the End.
- Inside the body, a route is {"node": id}, {"repeat": "<body node>"} (start the next round there) or
  {"exit": "<exit name>"} (leave the Loop). Every exit and "budget_exhausted" (the rounds ran out) is published with
  the same result ports and routed in the Loop's "next".
- A new round sees only the outer data, the iteration number and the slots: nothing of the round before. What must
  reach the next round (a reviewer's notes for the writer, the draft to improve) is a slot: "initial" is outer data
  for the first round (a literal such as "(no notes yet)", or a run input), "current" is the body data the steps read
  in every round, and "feedback" gives, for every node a "repeat" route targets, the body data that becomes "current"
  in the next round. Every slot has a feedback entry for every repeat target, and that data must be there on every
  path that repeats. Never let a step read data that a later step of the same round writes.
"""

CHANGING = """
Changing an existing workflow: "The workflow now" below is what the author has. Return it whole with only the asked
change made and keep everything else as it is: the same node ids, data ids, run input names, handlers and pins
(agent:<Name>@r<N> included), routes and End ports. Workflows that call this one depend on its run inputs, its End's
ports and its returns: change those only when the author asks, and say so in reply. To change an Agent, list it with
its name and only the fields that change; when its ports or outcomes change, update every node that uses it. Do
not rename, remove or rebuild steps the author did not mention. When the change needs another structure (a revision
round needs a Loop), restructure only what it needs and say what moved.
"""
PROPOSE = PROPOSE_HEAD + GRAMMAR + CHANGING


def _pattern(agents: list[dict[str, Any]], workflow: dict[str, Any]) -> dict[str, Any]:
    return {"agents": agents, "workflow": {"schemaVersion": 4, "registry": "studio@1", "returns": ["completed"], **workflow}}


def _ag(name: str, instructions: str, ins: dict[str, str], outs: dict[str, str]) -> dict[str, Any]:
    return {"name": name, "instructions": instructions,
            "interface": {"inputs": ins, "outputs": outs, "outcomes": {"done": list(outs)}}}


T, B = {"type": "Text"}, {"type": "Boolean"}
_WRITER = _ag("Writer", "Write a short answer to the question from the notes only.",
              {"question": "Text", "notes": "Text"}, {"answer": "Text"})
_ACCURACY = _ag("Accuracy check", "Check that every statement of the answer is in the notes. ok is true when all are.",
                {"answer": "Text", "notes": "Text"}, {"problems": "Text", "ok": "Boolean"})
_STYLE = _ag("Style check", "Check that the answer is clear and polite. ok is true when it is.",
             {"answer": "Text"}, {"problems": "Text", "ok": "Boolean"})
_IN = {"question": {"type": "Text", "input": "question"}, "notes": {"type": "Text", "input": "notes"}}
_CHECKS = {"Accuracy": {"kind": "agent", "handler": "agent:Accuracy check", "in": {"answer": "answer", "notes": "notes"},
                        "out": {"problems": "acc_problems", "ok": "acc_ok"}, "next": {"done": {"node": "Style"}}},
           "Style": {"kind": "agent", "handler": "agent:Style check", "in": {"answer": "answer"},
                     "out": {"problems": "sty_problems", "ok": "sty_ok"}, "next": {"done": {"node": "AccuracyOk"}}}}
_CHECK_DATA = {"answer": T, "acc_problems": T, "acc_ok": B, "sty_problems": T, "sty_ok": B, "acc_case": T, "sty_case": T}

# small designs of other tasks (follow their shapes, not their content): each one is valid as it stands
PATTERNS = {
    "steps one after another": _pattern([_WRITER, _ACCURACY], {
        "entry": "Write",
        "data": {**_IN, "answer": T, "acc_problems": T, "acc_ok": B, "out_answer": T, "out_problems": T},
        "nodes": {"Write": {"kind": "agent", "handler": "agent:Writer", "in": {"question": "question", "notes": "notes"},
                            "out": {"answer": "answer"}, "next": {"done": {"node": "Accuracy"}}},
                  "Accuracy": dict(_CHECKS["Accuracy"], next={"done": {"node": "End"}}),
                  "End": {"kind": "end", "handler": "core.project@1", "in": {"answer": "answer", "problems": "acc_problems"},
                          "out": {"answer": "out_answer", "problems": "out_problems"}}}}),
    "two checks must both pass; on a failure the problems are returned (no retry)": _pattern([_WRITER, _ACCURACY, _STYLE], {
        "entry": "Write",
        "data": {**_IN, **_CHECK_DATA, "passed": {"type": "Text", "literal": "passed"},
                 "failed": {"type": "Text", "literal": "failed"}, "sty_result": T, "sty_status": T, "result": T,
                 "status": T, "out_result": T, "out_status": T},
        "nodes": {"Write": {"kind": "agent", "handler": "agent:Writer", "in": {"question": "question", "notes": "notes"},
                            "out": {"answer": "answer"}, "next": {"done": {"node": "Accuracy"}}},
                  **_CHECKS,
                  "AccuracyOk": {"kind": "branch", "in": {"selector": "acc_ok"}, "out": {"selected": "acc_case"},
                                 "next": {"true": {"node": "StyleOk"}, "false": {"node": "Outcome"}}},
                  "StyleOk": {"kind": "branch", "in": {"selector": "sty_ok"}, "out": {"selected": "sty_case"},
                              "next": {"true": {"node": "StyleOutcome"}, "false": {"node": "StyleOutcome"}}},
                  "StyleOutcome": {"kind": PICK, "branch": "StyleOk",
                                   "cases": {"true": {"result": "answer", "status": "passed"},
                                             "false": {"result": "sty_problems", "status": "failed"}},
                                   "out": {"result": "sty_result", "status": "sty_status"}, "next": {"done": {"node": "Outcome"}}},
                  "Outcome": {"kind": PICK, "branch": "AccuracyOk",
                              "cases": {"true": {"result": "sty_result", "status": "sty_status"},
                                        "false": {"result": "acc_problems", "status": "failed"}},
                              "out": {"result": "result", "status": "status"}, "next": {"done": {"node": "End"}}},
                  "End": {"kind": "end", "handler": "core.project@1", "in": {"result": "result", "status": "status"},
                          "out": {"result": "out_result", "status": "out_status"}}}}),
    "revise until both checks pass, at most 3 rounds (the notes reach the next round through slots)": _pattern([
        _ag("Writer", "Write a short answer to the question from the notes only. When there are problems from the last "
                      "round, fix them.", {"question": "Text", "notes": "Text", "accuracy_problems": "Text",
                                           "style_problems": "Text"}, {"answer": "Text"}), _ACCURACY, _STYLE], {
        "entry": "Revise",
        "data": {**_IN, "none_yet": {"type": "Text", "literal": "(none yet)"}, "final": T, "why": {"type": "ExitReason"},
                 "out_answer": T, "out_reason": {"type": "ExitReason"}},
        "nodes": {"Revise": {
            "kind": "loop", "entry": "Write", "maxIterations": 3, "iteration": "round",
            "slots": {"acc_notes": {"initial": "none_yet", "current": "acc_prev", "feedback": {"Write": "acc_problems"}},
                      "sty_notes": {"initial": "none_yet", "current": "sty_prev", "feedback": {"Write": "sty_problems"}}},
            "data": {"round": {"type": "Iteration"}, "acc_prev": T, "sty_prev": T, **_CHECK_DATA},
            "nodes": {"Write": {"kind": "agent", "handler": "agent:Writer",
                                "in": {"question": "question", "notes": "notes", "accuracy_problems": "acc_prev",
                                       "style_problems": "sty_prev"},
                                "out": {"answer": "answer"}, "next": {"done": {"node": "Accuracy"}}},
                      **_CHECKS,
                      "AccuracyOk": {"kind": "branch", "in": {"selector": "acc_ok"}, "out": {"selected": "acc_case"},
                                     "next": {"true": {"node": "StyleOk"}, "false": {"repeat": "Write"}}},
                      "StyleOk": {"kind": "branch", "in": {"selector": "sty_ok"}, "out": {"selected": "sty_case"},
                                  "next": {"true": {"exit": "accepted"}, "false": {"repeat": "Write"}}}},
            "publish": {"accepted": {"answer": "answer"}, "budget_exhausted": {"answer": "answer"}},
            "out": {"answer": "final", "reason": "why"}, "next": {"accepted": "End", "budget_exhausted": "End"}},
            "End": {"kind": "end", "handler": "core.project@1", "in": {"answer": "final", "reason": "why"},
                    "out": {"answer": "out_answer", "reason": "out_reason"}}}}),
    "a person approves before an action that writes": _pattern([_WRITER], {
        "entry": "Write",
        "data": {**_IN, "answer": T, "decision": B, "receipt": T, "out_answer": T},
        "nodes": {"Write": {"kind": "agent", "handler": "agent:Writer", "in": {"question": "question", "notes": "notes"},
                            "out": {"answer": "answer"}, "next": {"done": {"node": "Approve"}}},
                  "Approve": {"kind": "wait", "handler": "core.grant-approval@1", "in": {"subject": "answer"},
                              "out": {"approved": "decision"},
                              "next": {"approved": {"node": "Record"}, "refused": {"node": "End"}, "timeout": {"node": "End"}}},
                  "Record": {"kind": "task", "handler": "core.authorized-write@1",
                             "in": {"subject": "answer", "approval": "decision"}, "out": {"receipt": "receipt"},
                             "next": {"done": {"node": "End"}}},
                  "End": {"kind": "end", "handler": "core.project@1", "in": {"answer": "answer"},
                          "out": {"answer": "out_answer"}}}}),
}


def _short(x: Any, n: int = 2000) -> str:
    s = x if isinstance(x, str) else json.dumps(x, ensure_ascii=False, sort_keys=True)
    return s if len(s) <= n else s[:n] + "…"


def _agents(db, actor: str, project: str) -> list[dict[str, Any]]:
    from . import access
    hidden = access.hidden(db, actor, project)
    out = []
    for d in db.execute("SELECT * FROM definition WHERE project_id=? AND kind='agent' AND archived=0 ORDER BY created_seq",
                        (project,)):
        rev = quickagent._latest(db, d["def_id"])
        if rev is None or d["def_id"] in hidden:
            continue
        b = loads(rev["body"])
        out.append({"name": d["name"], "definition": d["def_id"], "revision": rev["rev_id"], "number": rev["number"],
                    "instructions": b.get("instructions") or "", "interface": b.get("interface") or {},
                    "live": quickagent.is_live_model(db, project, b.get("model"))})
    return out


def _capabilities(db, actor: str, project: str, def_id: str) -> dict[str, Any]:
    """The actions, Waits and Ends of the project's release (their ports, outcomes and effect) and the callable
    workflows, as the prompt lists them."""
    pal = service.palette(db, actor, project)
    desc = release.descriptors(db)
    hs = []
    for h in pal["handlers"]:
        if h["kind"] not in ("task", "end", "wait"):
            continue
        d = desc.get(h["name"]) or {}
        hs.append({"handler": h["name"], "kind": h["kind"], "title": h["title"],
                   "does": _short(d.get("description") or h.get("doc") or "", 400),
                   "inputs": {p["name"]: (p["type"] if p.get("required", True) and not p.get("grant") else
                                          {"type": p["type"], **({"required": False} if not p.get("required", True) else {}),
                                           **({"grant": p["grant"]} if p.get("grant") else {})}) for p in h["inputs"]},
                   "outputs": {p["name"]: (p["type"] if not p.get("grant") else {"type": p["type"], "grant": p["grant"]})
                               for p in h["outputs"]},
                   "outcomes": h.get("outputSets") or {o: [] for o in h["outcomes"]},
                   **({"effect": d.get("effect", "none")} if h["kind"] == "task" else {}),
                   **({"statuses": h["statuses"]} if h["kind"] == "end" and h.get("statuses") else {})})
    calls = [c for c in pal.get("calls") or [] if c["id"] != def_id]
    return {"handlers": hs, "types": sorted(pal["types"]), "calls": calls}


def _history(db, thread_id: str, before: int) -> list[str]:
    rows = db.execute("SELECT * FROM copilot_message WHERE thread_id=? AND seq<? ORDER BY seq DESC LIMIT ?",
                      (thread_id, before, HISTORY)).fetchall()
    out = []
    # the newest design that could not be applied is shown whole, so that a repair starts from it
    broken = next((r["msg_id"] for r in rows if r["role"] != "author" and r["status"] == "done" and (
        (loads(r["meta"]) or {}).get("unrealised") or (r["proposal_status"] == "open" and not (loads(r["proposal"]) or {}).get("valid", True)))), None)
    for r in reversed(rows):
        if r["role"] == "author":
            about = ", ".join(_targets(r["target"]))
            ins = [f"{i.get('name')} ({i.get('mediaType')})" for i in _item_records(r)]
            out.append(f"AUTHOR ({r['mode']}{', about ' + about if about else ''}): {_short(r['text'])}"
                       + (f" [with inputs, sent with that message: {', '.join(ins)}]" if ins else ""))
        elif r["status"] == "done":
            p = loads(r["proposal"])
            line = f"ASSISTANT: {_short(r['text'])}"
            meta = loads(r["meta"]) or {}
            if meta.get("questions"):
                line += "\n  (asked: " + " | ".join(_short(q, 300) for q in meta["questions"]) + ")"
            if p is not None:
                line += f"\n  (proposed a design; the author {dict(open='has not applied it yet', applied='APPLIED it', discarded='discarded it').get(r['proposal_status'], '-')})"
            if r["msg_id"] == broken:
                d = (p or {}).get("design") or meta.get("design")
                errs = service.errors_of((p or {}).get("diagnostics") or meta.get("diagnostics") or [])
                line += ("\n  (that design could not be applied; it was: " + _short(d, 16000) + "\n  its problems: "
                         + "; ".join(f"{e.get('path')}: {e.get('message')}" for e in errs[:30]) + ")")
            out.append(line)
        elif r["status"] == "failed":
            out.append("ASSISTANT: (no answer: " + _short(r["error"] or "", 300) + ")")
    return out


def build_prompt(db, actor: str, msg_id: str) -> tuple[str, dict[str, Any]]:
    """The prompt of the pending answer `msg_id` and what the turn needs (thread, base, mode)."""
    ans = db.execute("SELECT * FROM copilot_message WHERE msg_id=?", (msg_id,)).fetchone()
    t = _thread(db, actor, ans["thread_id"])
    q = db.execute("SELECT * FROM copilot_message WHERE thread_id=? AND seq=?", (t["thread_id"], ans["seq"] - 1)).fetchone()
    d = definition(db, t["def_id"])
    project = db.execute("SELECT name FROM project WHERE project_id=?", (t["project_id"],)).fetchone()
    base = (loads(ans["meta"]) or {}).get("base") or service.empty_body("workflow")
    caps = _capabilities(db, actor, t["project_id"], t["def_id"])
    agents = _agents(db, actor, t["project_id"])
    # (a new project's starter is an End not yet configured: nothing is designed)
    empty = all(isinstance(n, dict) and n.get("kind") == "end" and not n.get("handler")
                for n in (base.get("nodes") or {}).values())
    parts = [GUIDE, DISCUSS if ans["mode"] == "discuss" else PROPOSE % {"pick": PICK}]
    if ans["mode"] == "propose":
        parts.append("Examples of complete designs for other tasks (follow their shapes, not their content):")
        parts += [f"- {k}: {json.dumps(v, ensure_ascii=False)}" for k, v in PATTERNS.items()]
    parts += ["", f"Project: {project[0] if project else t['project_id']}. Workflow: {d['name']}."]
    for kind, what in (("task", "Actions (task nodes)"), ("wait", "Waits"), ("end", "Ends")):
        parts.append(f"{what} you may use: " + json.dumps([h for h in caps["handlers"] if h["kind"] == kind],
                                                          ensure_ascii=False))
    parts.append("Types: " + ", ".join(caps["types"]) + " (use Text for prose, Boolean for yes/no, Integer for counts).")
    if caps["calls"]:
        parts.append("Callable workflows of the project: " + json.dumps(caps["calls"], ensure_ascii=False))
    if agents:
        parts.append("Project Agents (reuse one by its name; change one by listing it with the same name): " + json.dumps(
            [{k: (_short(v, 600) if k == "instructions" else v) for k, v in a.items() if k in ("name", "instructions", "interface")}
             for a in agents], ensure_ascii=False))
    shown = _named(db, t["project_id"], base, agents)
    parts.append("The workflow now: " + ("empty — nothing is designed yet; start from the author's words."
                                         if empty else json.dumps(shown, ensure_ascii=False)))
    targets = _targets(ans["target"])
    if len(targets) > 1:
        parts.append(f"The author has selected these {len(targets)} parts of the workflow together:")
        for tgt in targets:
            if tgt.startswith("data:"):
                parts.append(f"- the data {tgt[5:]}: "
                             + json.dumps((base.get("data") or {}).get(tgt[5:]), ensure_ascii=False))
            else:
                parts.append(f"- the step {tgt}: " + json.dumps(_node_at(shown, tgt), ensure_ascii=False))
        parts.append("Their message is about these together (how they work with each other, their design, refining "
                     "them) unless it says otherwise. When you change them, change what they need around them so "
                     "everything still fits, and leave the other steps as they are unless they must change.")
    elif targets:
        tgt = targets[0]
        if tgt.startswith("data:"):
            rec = (base.get("data") or {}).get(tgt[5:])
            parts.append(f"The author has selected the data {tgt[5:]}: {json.dumps(rec, ensure_ascii=False)}. Their "
                         "message is about it unless it says otherwise; keep the rest working.")
        else:
            node = _node_at(shown, tgt)
            parts.append(f"The author has selected the step {tgt}: {json.dumps(node, ensure_ascii=False)}. Their message "
                         "is about it unless it says otherwise; change what it needs around it so everything still fits.")
    hist = _history(db, t["thread_id"], q["seq"] if q else ans["seq"])
    if hist:
        parts += ["", "The conversation so far:", *hist]
    items = _load_items(db, q) if q is not None and q["role"] == "author" else []
    words = q["text"] if q is not None and q["text"] else (
        "Generate the design from our conversation so far." if ans["mode"] == "propose" else
        "(no text: see the inputs below)" if items else "")
    parts += ["", "The author's message:", words]
    images: list[tuple[str, bytes]] = []
    if items:
        parts += ["", f"The message comes with {len(items)} input{'s' if len(items) > 1 else ''}, in this order; they are "
                  "part of what the author asks (a sketch, a screenshot, a document, notes …):"]
        for n, it in enumerate(items, 1):
            if it["kind"] == "image":
                f = _input_file(n, it)
                images.append((f, it["data"]))
                parts.append(f"Input {n}: {it['name']} ({it['mediaType']}): the image attached to this turn as the file {f}.")
            else:
                tag = _marker(n, it["text"], it["digest"])
                parts += [f"Input {n}: {it['name']} ({it['mediaType']}): a document, in full between <<<{tag} and {tag}>>>:",
                          f"<<<{tag}", it["text"], f"{tag}>>>"]
    meta = loads(ans["meta"]) or {}
    return "\n".join(parts), {"thread": dict(t), "base": base, "mode": ans["mode"], "agents": agents, "images": images,
                              "targets": targets, "choice": {**(meta.get("choice") or {}), "session": meta.get("session")},
                              "agent": {"_agent_feature": FEATURE, "_agent_action": meta.get("agent_action") or {},
                                        **({"_agent_effective": meta["agent_config"]} if isinstance(meta.get("agent_config"), dict) else {})}}


def _node_at(body: dict[str, Any], path: str) -> Any:
    nodes, node = body.get("nodes") or {}, None
    for part in path.split("/"):
        node = nodes.get(part) if isinstance(nodes, dict) else None
        nodes = (node or {}).get("nodes") if isinstance(node, dict) else None
    return node


def _named(db, project: str, body: dict[str, Any], agents: list[dict[str, Any]]) -> dict[str, Any]:
    """`body` with every Agent node of a project Agent naming it as a design does: `agent:<Name>` for its latest
    revision, `agent:<Name>@r<N>` for an older one it pins (kept exactly by `realise`)."""
    latest = {release.agent_handler_name(a["revision"]): a["name"] for a in agents}
    out = copy.deepcopy(body)
    for _, n in release.handler_refs(out):
        h = n.get("handler")
        if n.get("kind") != "agent" or not isinstance(h, str):
            continue
        if h in latest:
            n["handler"] = "agent:" + latest[h]
        elif h.startswith("agent."):
            row = release._rev(db, h[6:])
            if row is not None and row["kind"] == "agent" and row["project_id"] == project:
                n["handler"] = f"agent:{row['name']}@r{row['number']}"
    return out


# --------------------------------------------------------------------------- realising a design
class _Rollback(Exception):
    def __init__(self, result: Any):
        super().__init__("dry run")
        self.result = result


def _design_problems(design: Any) -> list[dict[str, Any]]:
    if not isinstance(design, dict):
        return [service.diag("design", "invalid_design", "design is an object {agents, workflow}")]
    out = []
    agents = design.get("agents", [])
    if not isinstance(agents, list) or len(agents) > AGENT_LIMIT:
        out.append(service.diag("design.agents", "invalid_design", f"agents is a list of at most {AGENT_LIMIT} Agents"))
    else:
        seen = set()
        for i, a in enumerate(agents):
            if not isinstance(a, dict) or not isinstance(a.get("name"), str) or not service.NAME.fullmatch(a["name"].strip()):
                out.append(service.diag(f"design.agents.{i}.name", "invalid_name",
                                        "an Agent has a name of 1-80 letters, digits, spaces or ._-"))
                continue
            if a["name"].strip().lower() in seen:
                out.append(service.diag(f"design.agents.{i}.name", "duplicate_agent", f"{a['name']} is listed twice"))
            seen.add(a["name"].strip().lower())
            if "instructions" in a and not isinstance(a["instructions"], str):
                out.append(service.diag(f"design.agents.{i}.instructions", "invalid_instructions", "instructions are text"))
    wf = design.get("workflow")
    if not isinstance(wf, dict):
        out.append(service.diag("design.workflow", "invalid_design", "workflow is the whole graph (an object)"))
    else:
        # Preview and diff traverse the graph even when semantic validation finds errors. Check the
        # container shapes they rely on first so malformed CLI replies go through diagnostic repair.
        statuses = wf.get("returns", ["completed"])
        if not isinstance(statuses, list) or not all(isinstance(x, str) for x in statuses):
            out.append(service.diag("design.workflow.returns", "bad_returns", "returns must be a list of status names"))

        def scope(graph, path):
            for key in ("data", "nodes"):
                if not isinstance(graph.get(key, {}), dict):
                    out.append(service.diag(f"{path}.{key}", "invalid_design", f"{key} must be an object"))
            if not isinstance(graph.get("nodes"), dict):
                return
            for name, node in graph["nodes"].items():
                where = f"{path}.nodes.{name}"
                if not isinstance(node, dict) or not isinstance(node.get("kind"), str):
                    out.append(service.diag(where, "invalid_design", "each node must be an object with a kind"))
                elif node["kind"] == "loop":
                    scope(node, where)
                elif node["kind"] == "fork":
                    arms = node.get("arms", [])
                    if not isinstance(arms, list) or any(not isinstance(a, dict) or not isinstance(a.get("node"), str)
                                                        for a in arms):
                        out.append(service.diag(f"{where}.arms", "invalid_design", "fork arms must list node targets"))
                elif node["kind"] == "workflowAgent":
                    ref = node.get("workflow")
                    if (not isinstance(ref, dict) or not isinstance(ref.get("id"), str) or not ref["id"].strip()
                            or type(ref.get("revision")) is not int or not 0 < ref["revision"] < 2**63):
                        out.append(service.diag(f"{where}.workflow", "invalid_design",
                                                "workflow requires a string id and a positive integer revision"))
        scope(wf, "design.workflow")
    return out


def _identities(db, project: str, existing: dict[str, dict[str, Any]], design: dict[str, Any]) -> dict[str, Any]:
    """Every project Agent the design names, as it is now: `name` (lower case) → {definition, revision, number} of
    its latest revision, or None when no Agent has that name; `name@rN` → that exact revision (None: not there)."""
    names = {a["name"].strip().lower() for a in design.get("agents") or []}
    exact = set()
    for _, n in release.handler_refs(design.get("workflow") or {}):
        h = n.get("handler")
        if n.get("kind") == "agent" and isinstance(h, str) and h.startswith("agent:"):
            nm, _, rn = h[6:].strip().lower().partition("@r")
            (exact.add((nm, rn)) if rn else names.add(nm))
    out: dict[str, Any] = {}
    for nm in sorted(names):
        a = existing.get(nm)
        out[nm] = {"definition": a["definition"], "revision": a["revision"], "number": a["number"]} if a else None
    for nm, rn in sorted(exact):
        a, row = existing.get(nm), None
        if a is not None and rn.isdigit():
            row = db.execute("SELECT rev_id, number FROM revision WHERE def_id=? AND number=? AND project_id=?",
                             (a["definition"], int(rn), project)).fetchone()
        out[f"{nm}@r{rn}"] = {"definition": a["definition"], "revision": row["rev_id"], "number": row["number"]} \
            if row is not None else None
    return out


def _drift(was: dict[str, Any], now: dict[str, Any]) -> str | None:
    for k in sorted(set(was) | set(now)):
        x, y = was.get(k), now.get(k)
        if x == y:
            continue
        if x is None:
            return f"an Agent named {k} was made since this proposal"
        if y is None:
            return f"the Agent {k} is gone since this proposal"
        return f"the Agent {k} is at r{y['number']} now (the proposal was made with r{x['number']})"
    return None


def _scope_reach(nodes: dict[str, Any]) -> dict[str, set[str]]:
    """Node → the nodes of the same scope a run reaches after it ({"node"} routes; a Loop's exits at the top)."""
    edges: dict[str, set[str]] = {}
    for nid, n in nodes.items():
        nx = n.get("next") if isinstance(n, dict) else None
        tg = set()
        for r in (nx or {}).values() if isinstance(nx, dict) else ():
            t = r.get("node") if isinstance(r, dict) else r
            if isinstance(t, str) and t in nodes:
                tg.add(t)
        if isinstance(n, dict) and n.get("kind") == "fork":
            tg |= {a.get("node") for a in n.get("arms") or [] if isinstance(a, dict) and a.get("node") in nodes}
        edges[nid] = tg
    out = {}
    for nid in nodes:
        seen, todo = set(), list(edges.get(nid, ()))
        while todo:
            x = todo.pop()
            if x not in seen:
                seen.add(x)
                todo += edges.get(x, ())
        out[nid] = seen
    return out


def _later_reads(body: dict[str, Any]) -> list[dict[str, Any]]:
    """A step that reads data a later step of its own scope writes (an optional port lets the validator accept it):
    it never has that value when it runs."""
    prod = grammar.producers_of(body)
    out = []

    def scope(nodes: Any, prefix: str) -> None:
        if not isinstance(nodes, dict):
            return
        reach = _scope_reach(nodes)
        for nid, n in nodes.items():
            if not isinstance(n, dict):
                continue
            for port, did in (n.get("in") or {}).items() if isinstance(n.get("in"), dict) else ():
                pp, pport = prod.get(did, (None, None)) if isinstance(did, str) else (None, None)
                if not pp or not pp.startswith(prefix) or "/" in pp[len(prefix):] or pport.startswith(("slots.", "iteration")):
                    continue
                src = pp[len(prefix):]
                if src != nid and src in reach.get(nid, ()):
                    where = f"nodes.{(prefix + nid).replace('/', '.nodes.')}.in.{port}"
                    out.append(service.diag(where, "reads_later_output",
                                            f"{prefix}{nid} reads {did}, which {prefix}{src} writes after it: it never has "
                                            f"that value when it runs",
                                            "to give a step what a later step said, repeat in a Loop and carry the value "
                                            "with a slot (initial, current, feedback for the repeat target); otherwise "
                                            "remove the binding"))
            if n.get("kind") == "loop":
                scope(n.get("nodes"), f"{prefix}{nid}/")
    scope(body.get("nodes"), "")
    return out


def _moved_pins(db, base: dict[str, Any], body: dict[str, Any], latest: set[str],
                target: str | list[str] | None) -> list[dict[str, Any]]:
    """Warnings: a step that pinned an older revision of an Agent pins another one now, without being a step the
    author asked about."""
    asked = set(_targets(target))
    now = dict(release.handler_refs(body))
    out = []
    for path, n in release.handler_refs(base):
        h0, m = n.get("handler"), now.get(path)
        if n.get("kind") != "agent" or not isinstance(h0, str) or not h0.startswith("agent.") or h0 in latest:
            continue
        h1 = (m or {}).get("handler")
        if not isinstance(h1, str) or h1 == h0 or not h1.startswith("agent.") or path in asked:
            continue
        r0, r1 = release._rev(db, h0[6:]), release._rev(db, h1[6:])
        if r0 is not None and r1 is not None and r0["def_id"] == r1["def_id"]:
            d = service.diag(f"nodes.{path.replace('/', '.nodes.')}.handler", "pin_moved",
                             f"{path} pinned {r0['name']} r{r0['number']} and now pins r{r1['number']}",
                             f"keep agent:{r0['name']}@r{r0['number']} unless that step should change")
            out.append(dict(d, severity="warning"))
    return out


def realise(db, actor: str, project: str, def_id: str, design: dict[str, Any], base: dict[str, Any],
            live: dict[str, Any] | None, expect: dict[str, Any] | None = None,
            target: str | list[str] | None = None) -> dict[str, Any]:
    """Make the design's Agents (new ones on `live`, else the shared local Model; a changed one at its next revision),
    resolve every `agent:<Name>` (latest) and `agent:<Name>@r<N>` (that revision) handler and validate the whole
    graph. `expect`: the Agent identities the preview saw (`_identities`); any drift is `stale_revision`, so an Agent
    made or changed since is never overwritten or silently pinned. Returns the body, the Agents (with what
    changed), the identities, the diagnostics, the diff, the affected callers and the other workflows that use a
    changed Agent. Writes: call it in a transaction (rolled back for a preview)."""
    probs = _design_problems(design)
    if probs:
        raise rejected("the design is not complete", "invalid_design", probs)
    agents_now = _agents(db, actor, project)
    existing = {a["name"].lower(): a for a in agents_now}
    ids = _identities(db, project, existing, design)
    if expect is not None:
        why = _drift(expect, ids)
        if why:
            raise conflict(f"{why}: ask the agent again (Regenerate)", "stale_revision")
    report: list[dict[str, Any]] = []
    handlers: dict[str, str] = {}  # agent name (lower) -> handler
    moved: dict[str, str] = {}  # the latest handler of a changed Agent -> its new handler
    for i, a in enumerate(design.get("agents") or []):
        name = a["name"].strip()
        old = existing.get(name.lower())
        fields = {k: a[k] for k in ("instructions", "interface") if k in a}
        try:
            if old is None:
                if "interface" not in a:
                    raise rejected(f"the new Agent {name} has no interface", "invalid",
                                   [service.diag("interface", "missing_interface", "a new Agent declares its ports and outcomes")])
                made = quickagent.create_agent(db, actor, project, dict(fields, name=name,
                                                                        **({"liveModel": live} if live else {})))
                report.append({"name": made["name"], "change": "new", "definition": made["definition"],
                               "revision": made["revision"], "instructions": made["body"]["instructions"],
                               "interface": made["body"]["interface"], "live": bool(live), "fields": sorted(fields)})
            else:
                changed = [k for k in fields if fields[k] != {"instructions": old["instructions"],
                                                              "interface": old["interface"]}[k]]
                if not changed:
                    handlers[name.lower()] = release.agent_handler_name(old["revision"])
                    continue
                made = quickagent.apply_agent(db, actor, old["definition"],
                                              {"baseRevision": old["revision"], **{k: fields[k] for k in changed}})
                moved[release.agent_handler_name(old["revision"])] = made["handler"]
                report.append({"name": made["name"], "change": "changed", "definition": made["definition"],
                               "from": {"revision": old["revision"], "number": old["number"]},
                               "revision": made["revision"], "number": made["number"],
                               "instructions": made["body"]["instructions"], "interface": made["body"]["interface"],
                               "was": {k: old[k] for k in changed}, "fields": changed, "live": old["live"]})
        except service.ApiError as exc:
            if exc.code in ("stale_revision", "agent_draft", "name_taken", "live_off", "provider_unavailable",
                            "skill_modified", "skill_draft"):
                raise
            ds = (exc.details or {}).get("diagnostics") or [service.diag("", exc.code, exc.message)]
            raise rejected(f"the Agent {name} is not valid: {exc.message}", "invalid_design",
                           [dict(x, path=f"design.agents.{i}.{x.get('path', '')}".rstrip(".")) for x in ds])
        handlers[name.lower()] = made["handler"]
    body = copy.deepcopy(design["workflow"])
    body.setdefault("schemaVersion", 4)
    body.setdefault("registry", "studio@1")
    body.setdefault("returns", ["completed"])
    body.pop("id", None), body.pop("revision", None), body.pop("title", None)
    unknown: list[dict[str, Any]] = []
    for path, n in release.handler_refs(body):
        h = n.get("handler")
        if n.get("kind") != "agent" or not isinstance(h, str):
            continue
        where = f"nodes.{path.replace('/', '.nodes.')}.handler"
        if h.startswith("agent:"):
            nm, _, rn = h[6:].strip().lower().partition("@r")
            got = ids.get(f"{nm}@r{rn}") if rn else None
            if rn and got is not None:
                n["handler"] = release.agent_handler_name(got["revision"])
            elif rn:
                unknown.append(service.diag(where, "unknown_agent", f"{h[6:]}: the project has no such Agent revision",
                                            "name the Agent without @r<N> to use its latest revision"))
            elif nm in handlers:
                n["handler"] = handlers[nm]
            elif nm in existing:
                n["handler"] = release.agent_handler_name(existing[nm]["revision"])
            else:
                unknown.append(service.diag(where, "unknown_agent",
                                            f"{h[6:]} is neither a project Agent nor one of the design's Agents",
                                            "list it in design.agents with its instructions and interface"))
        elif h in moved:
            n["handler"] = moved[h]
    latest = {release.agent_handler_name(a["revision"]) for a in agents_now}
    diags = unknown + service.validate_component(db, project, "workflow", body, actor, def_id) + _later_reads(body) \
        + _moved_pins(db, base, body, latest, target)
    names = {release.agent_handler_name(a["revision"]): f"{a['name']} r{a['number']}" for a in existing.values()}
    names |= {release.agent_handler_name(r["revision"]): f"{r['name']} r{r.get('number', 1)}" for r in report}
    return {"body": body, "agents": report, "identities": ids, "diagnostics": diags,
            "diff": diff(base, body, lambda h: _label(db, h, names)),
            "callers": callers(db, actor, def_id, base, body),
            "users": users(db, actor, def_id, report)}


def _label(db, h: Any, names: dict[str, str]) -> str:
    if not isinstance(h, str):
        return "?"
    if h in names:
        return names[h]
    if h.startswith("agent."):
        row = release._rev(db, h[6:])
        if row is not None:
            return f"{definition(db, row['def_id'])['name']} r{row['number']}"
    return h


KIND_WORDS = {"agent": "Agent", "end": "End", "branch": "Branch", "fork": "Fork", "join": "Join",
              "loop": "Loop", "wait": "Wait", "task": "Action", "decision": "Decision", "workflowAgent": "Child workflow"}


def diff(base: dict[str, Any], body: dict[str, Any], label) -> list[dict[str, Any]]:
    """What a proposal changes, step by step, in words: added, removed and changed nodes (their kind, Agent or
    handler, wiring and routes), data, the entry and the returns."""
    out: list[dict[str, Any]] = []
    a, b = dict(release.handler_refs(base)), dict(release.handler_refs(body))

    def what(n: dict[str, Any]) -> str:
        k = KIND_WORDS.get(n.get("kind"), n.get("kind") or "?")
        if n.get("kind") == "workflowAgent":
            w = n.get("workflow") or {}
            return f"{k} {w.get('id')} r{w.get('revision')}"
        return f"{k} {label(n['handler'])}" if n.get("handler") else k

    def routes(n: dict[str, Any]) -> str:
        nx = n.get("next")
        if not isinstance(nx, dict):
            return ""
        return ", ".join(f"{o} → {r.get('node') or ('repeat ' + str(r.get('repeat'))) if isinstance(r, dict) and ('node' in r or 'repeat' in r) else (('exit ' + str(r.get('exit'))) if isinstance(r, dict) else str(r))}" for o, r in nx.items())

    for path in [p for p in b if p not in a]:
        n = b[path]
        out.append({"item": path, "change": "added", "text": f"Add {path}: {what(n)}" + (f" ({routes(n)})" if routes(n) else "")})
    for path in [p for p in a if p not in b]:
        out.append({"item": path, "change": "removed", "text": f"Remove {path} ({what(a[path])})"})
    for path in [p for p in b if p in a]:
        x, y = a[path], b[path]
        if x.get("kind") == "loop" and y.get("kind") == "loop":
            x = {k: v for k, v in x.items() if k not in ("nodes", "data")}
            y = {k: v for k, v in y.items() if k not in ("nodes", "data")}
        if service.canonical(x) == service.canonical(y):
            continue
        bits = []
        if (x.get("kind"), x.get("handler"), x.get("workflow")) != (y.get("kind"), y.get("handler"), y.get("workflow")):
            bits.append(f"{what(x)} → {what(y)}")
        for side in ("in", "out"):
            if x.get(side) != y.get(side):
                bits.append(f"{'inputs' if side == 'in' else 'outputs'} rewired")
        if x.get("next") != y.get("next"):
            bits.append(f"routes: {routes(y) or 'none'}")
        rest = [k for k in set(x) | set(y) if k not in ("kind", "handler", "workflow", "in", "out", "next") and x.get(k) != y.get(k)]
        if rest:
            bits.append(", ".join(sorted(rest)) + " changed")
        out.append({"item": path, "change": "changed", "text": f"Change {path}: {'; '.join(bits)}"})

    def data(body_: dict[str, Any]) -> dict[str, Any]:
        recs = dict(body_.get("data") or {})
        for path, n in release.handler_refs(body_):
            if n.get("kind") == "loop":
                recs |= {f"{path}/{k}": v for k, v in (n.get("data") or {}).items()}
        return recs
    da, db_ = data(base), data(body)
    for k in db_:
        if k not in da:
            r = db_[k] if isinstance(db_[k], dict) else {}
            src = f"run input {r['input']}" if "input" in r else "a constant" if "literal" in r else "produced by a step"
            out.append({"item": f"data:{k}", "change": "added", "text": f"Add data {k} ({r.get('type')}, {src})"})
        elif da[k] != db_[k]:
            out.append({"item": f"data:{k}", "change": "changed", "text": f"Change data {k}: {_short(db_[k], 200)}"})
    for k in da:
        if k not in db_:
            out.append({"item": f"data:{k}", "change": "removed", "text": f"Remove data {k}"})
    if base.get("entry") != body.get("entry"):
        out.append({"item": "entry", "change": "changed", "text": f"Start at {body.get('entry') or '(none)'}"})
    if (base.get("returns") or []) != (body.get("returns") or []):
        out.append({"item": "returns", "change": "changed", "text": f"Returns {', '.join(body.get('returns') or [])}"})
    return out


def callers(db, actor: str, def_id: str, base: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    """The workflows that call this one (at a frozen revision) and whether the new public interface still fits them.
    A caller keeps calling the revision it pins; it is affected when the new one, once frozen and pinned, would not
    fit (another input, output or return)."""
    was, now = grammar.interface_of(base), grammar.interface_of(body)
    changes = []
    if was and now:
        for k, side in ((0, "input"), (1, "output")):
            for port in sorted(set(was[k]) | set(now[k])):
                if port not in now[k]:
                    changes.append(f"{side} {port} removed")
                elif port not in was[k]:
                    changes.append(f"{side} {port} added")
                elif was[k][port] != now[k][port]:
                    changes.append(f"{side} {port}: {was[k][port]} → {now[k][port]}")
        if sorted(was[2]) != sorted(now[2]):
            changes.append(f"returns {', '.join(was[2])} → {', '.join(now[2])}")
    elif was and not now:
        changes.append("no single End: it can no longer be called")
    seen: dict[str, dict[str, Any]] = {}
    for r in db.execute("SELECT rev_id, number FROM revision WHERE def_id=? ORDER BY number", (def_id,)):
        for dep in service.reverse_dependencies(db, actor, r["rev_id"])["dependents"]:
            if dep["kind"] == "workflow" and dep["definition"] != def_id:
                seen[f"{dep['definition']}|{dep['site']}"] = {"workflow": dep["definition"], "name": dep["name"],
                                                               "revision": dep["number"], "site": _site(dep["site"]),
                                                               "pins": r["number"]}
    return {"interfaceChanges": changes, "callers": list(seen.values()), "affected": bool(changes and seen)}


def _site(site: str) -> str:
    """`nodes.Loop.nodes.Ask.workflow` → `Loop/Ask` (a call site as the Designer names it)."""
    s = site.removeprefix("nodes.").removesuffix(".workflow").removesuffix(".handler")
    return s.replace(".nodes.", "/")


def users(db, actor: str, def_id: str, agents: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The other workflows whose frozen revisions use a changed Agent: they keep the revision they pin."""
    out = []
    for a in agents:
        if a["change"] != "changed":
            continue
        for r in db.execute("SELECT rev_id, number FROM revision WHERE def_id=? AND number<=?",
                            (a["definition"], a["from"]["number"])):
            for dep in service.reverse_dependencies(db, actor, r["rev_id"])["dependents"]:
                if dep["kind"] == "workflow" and dep["definition"] != def_id:
                    out.append({"agent": a["name"], "workflow": dep["definition"], "name": dep["name"],
                                "revision": dep["number"], "pins": r["number"]})
    return out


def preview(db, actor: str, project: str, def_id: str, design: dict[str, Any], base: dict[str, Any],
            live: dict[str, Any] | None, target: str | list[str] | None = None) -> dict[str, Any]:
    """`realise` rolled back: what Apply would make, nothing stored (the Agents' revision ids are not kept)."""
    try:
        with _savepoint(db):
            raise _Rollback(realise(db, actor, project, def_id, design, base, live, target=target))
    except _Rollback as r:
        return r.result


class _savepoint:
    def __init__(self, db):
        self.db = db

    def __enter__(self):
        self.db.execute("SAVEPOINT discussion_preview")

    def __exit__(self, *exc):
        self.db.execute("ROLLBACK TO discussion_preview")
        self.db.execute("RELEASE discussion_preview")
        return False


# --------------------------------------------------------------------------- one turn
def _action(agent: Any) -> dict[str, str]:
    """The message's own agent choice (agent_config: provider, model, variant, instructions; a single agent)."""
    from .. import agent_prefs

    if agent is None:
        return {}
    if not isinstance(agent, dict):
        raise bad("agent_config is {provider, model, variant, instructions}", location="agent_config")
    try:
        cfg = agent_prefs.AgentConfig(**agent)
    except Exception:  # noqa: BLE001 - pydantic's own message is about its fields
        raise bad("agent_config is {provider, model, variant, instructions} (short identifiers)", location="agent_config") from None
    act = agent_prefs.config_dict(cfg)
    if act.get("system_id"):  # refused, not dropped: the Designer's discussion is answered by a single agent
        raise bad("the Designer's discussion is answered by a single agent, not an agent system", location="agent_config.system_id")
    act.pop("system_id", None)
    return act


def _effective(ctx: Any, action: dict[str, str], session_id: str | None) -> dict[str, str]:
    from .. import agent_prefs

    eff = agent_prefs.resolve(ctx, FEATURE, session_id=session_id, action=action or None)
    return {k: v for k, v in eff.items() if k != "system_id"}


MODEL_KEYS = ("provider", "model", "variant")


async def _exact_session(svc: Any, base: Any, target: dict[str, Any], title: str) -> Any:
    """A session running exactly `target` (a resolved configuration or a choice an answer ran with): `base` when it
    already does, else a new one. A model or reasoning level `target` leaves out is the provider's own default, never
    filled in with the app's default model (that is `session_for_model`'s "default" of the legacy model picker)."""
    from ..errors import ApiError
    from ..sessions import clean_model

    provider = target.get("provider") or (base.provider if base is not None else None) or svc.ctx.providers.default_provider()
    if not provider:
        raise ApiError(503, "PROVIDER_UNAVAILABLE", "no default agent provider configured")
    svc.ctx.providers.get(provider)
    model, variant = clean_model(target.get("model") or None, target.get("variant") or None)
    if base is not None and (base.provider, base.model or None, base.variant or None) == (provider, model, variant):
        return base
    row = await svc._create_for_provider(provider, title or (base.display_name if base is not None else None))
    return svc.set_model(row.id, model, variant)


def _starting_point(base: Any, last: dict[str, Any] | None, prefs: dict[str, str]) -> dict[str, Any]:
    """The choice an answer starts from: the discussion's session, else the choice it last ran with, else the
    preferences."""
    if base is not None:
        return {"provider": base.provider, "model": base.model, "variant": base.variant}
    if last and last.get("provider"):
        return {k: last.get(k) for k in MODEL_KEYS}
    return {k: prefs.get(k) for k in MODEL_KEYS}


def kept_choice(start: dict[str, Any], action: dict[str, str]) -> dict[str, str]:
    """What of the starting point (the session's agent / model / level) a partial action keeps: the agent unless the
    action names another one (naming the same one changes nothing); the model too unless the action names a model;
    the level too unless the action names another model or a level. A model or level the session runs without stays
    cleared (""), never the one the preferences would give a new session."""
    p = start.get("provider")
    if not p or action.get("provider", p) != p:
        return {}
    same_model = (action.get("model") or None) == (start.get("model") or None)
    if "model" in action and not same_model:
        return {"provider": p}  # another model: its level is the preferences' / its default (the old one was for the old)
    # kept as the session has them, "" for none (cleared: the preferences' model / level are not filled in again); the
    # model the session already runs, named again (also cleared again), changes nothing either
    kept = {"provider": p, "model": start.get("model") or ""}
    return kept | ({} if "variant" in action else {"variant": start.get("variant") or ""})


async def choose(ctx: Any, last: dict[str, Any] | None, body: Any, title: str, *, agent: Any = None,
                 images: bool = False) -> dict[str, Any]:
    """The agent session that answers a message.

    `body` is the message's `model_choice` ({provider, model, variant}, the legacy picker) and `agent` its agent_config
    (agent_prefs "studio": provider / model / variant and extra instructions, for this answer only). Only one of them
    may choose the agent or model (both: refused, so that neither is silently ignored). With neither: the discussion's
    last session, else the choice it last ran with, else the "studio" preferences. A retry (`last` from check_retry)
    keeps the choice and instructions the failed answer was asked with unless the request replaces them: its saved
    action never overrides an explicit model_choice, and an action that names only a model keeps the original agent.
    The same session while the choice is the same, a new one otherwise (other discussions keep theirs). Refused as in
    any discussion: an agent the app does not enable or cannot start now, a malformed model; with `images` (the
    message has image inputs), an agent whose turn would not receive them (`images_unsupported`).
    -> the choice, with `agent` (the configuration the turn runs with) and `action` (the one recorded with it)."""
    from ..agents.base import ProviderError
    from ..errors import ApiError
    from ..models import AgentSession
    from ..sessions import ModelChoiceIn, SessionService

    if body is not None and not isinstance(body, dict):
        raise bad("model_choice is {provider, model, variant}", location="model_choice")
    try:
        pick = ModelChoiceIn(**{k: body.get(k) for k in MODEL_KEYS if body.get(k)}) if body else None
    except Exception:  # noqa: BLE001 - pydantic's own message is about its fields
        raise bad("model_choice is {provider, model, variant} (short identifiers)", location="model_choice") from None
    explicit = agent is not None
    action = _action(agent) if explicit else dict((last or {}).get("action") or {})
    names_model = any(k in action for k in MODEL_KEYS)
    if explicit and names_model and pick is not None:
        raise bad("choose the agent and model either in model_choice or in agent_config, not in both", location="agent_config")
    if not explicit and (pick is not None or names_model):
        # a retry with another model_choice: the saved action's agent / model no longer apply (its instructions do)
        action = {k: v for k, v in action.items() if k not in MODEL_KEYS}
        names_model = False
    if last and "instructions" in last and "instructions" not in action:
        # a retry: the instructions the failed answer ran with (its receipt), unless this request clears or replaces them
        action["instructions"] = last["instructions"]
    svc = SessionService(ctx)
    base = None
    if last and last.get("session"):
        try:
            base = svc.get(last["session"])
        except ApiError:
            base = None
    try:
        # the agent that answers, known before any session is made: a refusal leaves no session behind (none in the
        # app, none on a remote agent server that makes its sessions at once)
        if names_model:
            # this message's agent / model: what it names replaces the starting point; "" clears (the provider's default)
            start = _starting_point(base, last, _effective(ctx, {}, None))
            target = _effective(ctx, {**kept_choice(start, action), **action}, None)
            provider = target.get("provider") or (base.provider if base is not None else None)
        elif pick is not None:
            provider = pick.provider or (base.provider if base is not None else None)
        elif base is not None:
            provider = base.provider
        else:
            # a new session for the choice the discussion last ran with (as it ran: a model it left out stays the
            # provider's default), else for a discussion's first answer the agent of the preferences
            target = _starting_point(None, last, _effective(ctx, {}, None))
            provider = target.get("provider")
        provider = provider or ctx.providers.default_provider()
        if provider:
            caps = await ctx.providers.capabilities(provider)
            if not caps.available:
                raise ApiError(503, "PROVIDER_UNAVAILABLE", caps.error or f"{provider} is unavailable",
                               location="model_choice.provider")
            if images and not _takes_images(caps):
                raise ApiError(409, "images_unsupported", f"{provider} in server mode (agents.{provider}.server_url) "
                               "cannot receive images: choose another agent, or send the message without images",
                               location="items")
        if names_model or (pick is None and base is None):
            sess = await _exact_session(svc, base, target, title)
        elif pick is not None:
            sess = await svc.session_for_model(base, pick, title)
        else:
            sess = base
        caps = await ctx.providers.capabilities(sess.provider)
    except ProviderError as exc:
        raise ApiError(409, "provider_unavailable", exc.message, location="model_choice.provider") from None
    if not caps.available:
        raise ApiError(503, "PROVIDER_UNAVAILABLE", caps.error or f"{sess.provider} is unavailable",
                       location="model_choice.provider")
    if images and not _takes_images(caps):  # (the session's own agent: the same as checked above)
        raise ApiError(409, "images_unsupported", f"{sess.provider} cannot receive images", location="items")
    if sess is not base:
        with ctx.db.write() as s:
            row = s.get(AgentSession, sess.id)
            if row is not None:
                row.origin = "agentsys"  # (design turns: not offered in the app's session pickers)
    # what the turn runs with: the session's agent and model (they are the choice), the action's / preferences' rest
    eff = {k: v for k, v in _effective(ctx, {k: v for k, v in action.items() if k not in MODEL_KEYS}, sess.id).items()
           if k not in MODEL_KEYS}
    eff |= {k: v for k, v in (("provider", sess.provider), ("model", sess.model), ("variant", sess.variant)) if v}
    return {"provider": sess.provider, "model": sess.model, "variant": sess.variant, "session": sess.id,
            "agent": eff, "action": action}


def _scratch(ctx: Any, thread_id: str) -> Path:
    cwd = Path(ctx.settings.state_dir) / "workflow-sandbox" / "discussions" / thread_id
    cwd.mkdir(parents=True, exist_ok=True)
    return cwd


async def _ask(ctx: Any, session: Any, msg_id: str, sid: str, prompt: str, cwd: Path,
               agent: dict[str, Any] | None = None, images: list[str] | None = None) -> tuple[str, dict[str, Any]]:
    """One turn of the discussion's session, as an ordinary job of the app's agent runner (streamed on
    /jobs/{id}/events, cancelled with /jobs/{id}/cancel, its permission requests relayed): its answer and who answered."""
    from ..models import Job, JobEvent
    from ..workflows.native.hostmodel import HostAgentModel

    if ctx.jobs is None:
        raise RuntimeError("this host runs no agent jobs")
    done: asyncio.Future = asyncio.get_running_loop().create_future()

    async def on_complete(job_id: str) -> None:
        with ctx.db.read() as s:
            job = s.get(Job, job_id)
            ev = s.query(JobEvent).filter_by(job_id=job_id, type="completed").order_by(JobEvent.seq.desc()).first()
            text = (json.loads(ev.payload_json).get("text") or "") if ev else ""
            res = (job.status, job.error_code, job.error_message, text) if job else ("failed", None, "the job is gone", "")
        if not done.done():
            done.set_result(res)

    jid = ctx.jobs.enqueue_turn(session_id=sid, thread_id=None, prompt=prompt, agent_message_id=None, kind="turn",
                                context={"_cwd": str(cwd), "_read_only": True, "_skill_list": [], **(agent or {}),
                                         **({"attachments": list(images)} if images else {})},
                                on_complete=on_complete)
    await asyncio.to_thread(session.write, _note, msg_id, {"job": jid})
    try:
        status, code, msg, text = await asyncio.wait_for(done, TIMEOUT)
    except TimeoutError:
        await ctx.jobs.cancel(jid)
        raise RuntimeError(f"the agent took longer than {int(TIMEOUT)} s") from None
    if status == "cancelled":
        raise Cancelled(msg or "cancelled")
    from ..review_agents import job_config

    ran = job_config(ctx, jid)  # the configuration the runner recorded (the receipt of the answer)
    if ran:
        # (json_patch semantics: a field the run did not use is removed, not kept from what it was asked with)
        await asyncio.to_thread(session.write, _note, msg_id, {"agent_config": {
            k: ran.get(k) for k in ("provider", "model", "variant", "system_id", "instructions", *ran)}})
    if status != "completed":
        raise RuntimeError(f"{code}: {msg}" if code and msg else msg or f"the agent turn {status}")
    return text, {**HostAgentModel(ctx, cwd)._observed(jid), "job": jid}


def _parse(text: str) -> dict[str, Any] | None:
    from ..workflows.live import _json_in

    got = _json_in(text or "")
    return got if isinstance(got, dict) and ("reply" in got or "design" in got) else None


def _strs(x: Any, n: int = 10) -> list[str]:
    return [str(i)[:1000] for i in x[:n]] if isinstance(x, list) else []


def _drop_inputs(ctx: Any, msg_id: str) -> None:
    _remove(_inputs_dir(ctx, msg_id), "a turn's image files")  # (already removed: nothing to do; a failure is logged)


def clean_inputs(ctx: Any) -> int:
    """At app start: remove the image files of turns no longer running (a turn the server stopped in the middle
    leaves them behind; its answer reads as interrupted). An entry that cannot be removed is logged and left.
    -> how many entries were removed."""
    d = Path(ctx.settings.state_dir) / "workflow-sandbox" / "discussion-inputs"
    try:
        entries = list(d.iterdir()) if d.is_dir() else []
    except OSError as exc:
        log.warning("studio discussions: cannot list %s: %s", d, exc)
        return 0
    gone = 0
    for x in entries:
        if x.name not in RUNNING and _remove(x, "an interrupted turn's image files"):
            gone += 1
    return gone


async def _close(ctx: Any, session: Any, msg_id: str, *result: Any) -> None:
    """Record the answer's result, its turn's image files removed first (the answer done means they are gone)."""
    await asyncio.to_thread(_drop_inputs, ctx, msg_id)
    await asyncio.to_thread(session.write, _finish, msg_id, *result)


async def answer(ctx: Any, session: Any, actor: str, msg_id: str, attempt: str) -> None:
    """Answer the pending message `msg_id` (in the background), its `attempt` (the id its pending write recorded): the
    agent's reply, a proposal realised and checked. When neither that nor the failure can be recorded, the attempt is
    `LOST`: the answer reads as interrupted at once (no restart needed), and can be retried."""
    RUNNING.add(msg_id)
    try:
        try:
            await _answer(ctx, session, actor, msg_id)
        except Cancelled:
            await _close(ctx, session, msg_id, "failed", "", "cancelled", None, {"errorCode": "CANCELLED"})
        except Exception as exc:  # noqa: BLE001 - every failure is the message's own result
            log.warning("discussion turn failed: %r", exc)
            msg = getattr(exc, "message", None) or str(exc) or type(exc).__name__
            await _close(ctx, session, msg_id, "failed", "", msg[:2000], None, {"errorCode": "FAILED"})
    except BaseException as exc:
        LOST.add(attempt)
        log.warning("discussion answer %s: its result could not be recorded: %r", msg_id, exc)
        if not isinstance(exc, Exception):
            raise
    finally:
        _drop_inputs(ctx, msg_id)  # (also when recording the result failed)
        RUNNING.discard(msg_id)


async def _answer(ctx: Any, session: Any, actor: str, msg_id: str) -> None:
    prompt, info = await asyncio.to_thread(session.read, build_prompt, actor, msg_id)
    t, choice = info["thread"], info["choice"]
    if not choice.get("session"):
        raise RuntimeError("no agent session was chosen for this message: send it again")
    attached = await asyncio.to_thread(_materialise, ctx, msg_id, info["images"])  # (removed before the result is recorded)
    cwd = _scratch(ctx, t["thread_id"])
    attempts: list[dict[str, Any]] = []
    ask = prompt
    for attempt in range(REPAIRS + 2):
        text, seen = await _ask(ctx, session, msg_id, choice["session"], ask, cwd, info.get("agent"), attached)
        got = _parse(text)
        attempts.append({"at": _now_iso(), "job": seen.get("job"),
                         "observed": {k: seen.get(k) for k in ("provider", "model", "variant", "reported")}})
        if got is None:
            if info["mode"] == "discuss" and text.strip() and attempt == 0 and "{" not in text:
                got = {"reply": text.strip()}
            elif attempt == 0:
                ask = prompt + "\n\nYour last answer was not one JSON object of the form asked for. Answer again with exactly that JSON object."
                continue
            else:
                raise ValueError("the agent's answer was not the JSON object it was asked for")
        reply = str(got.get("reply") or "").strip()[:TEXT_LIMIT]
        meta = {"questions": _strs(got.get("questions"), 5), "ready": bool(got.get("ready")),
                "assumptions": _strs(got.get("assumptions")), "attempts": attempts}
        if info["mode"] == "discuss" or "design" not in got:
            await _close(ctx, session, msg_id, "done", reply or "(no answer)", None, None, meta)
            return
        design = got["design"]
        live = live_for(ctx, choice.get("provider"), choice.get("model"))

        def check(db):
            return preview(db, actor, t["project_id"], t["def_id"], design, info["base"], live, info["targets"])
        try:
            res = await asyncio.to_thread(session.write, check)
            errs = service.errors_of(res["diagnostics"])
        except service.ApiError as exc:
            if exc.status != 422:
                raise
            res, errs = None, (exc.details or {}).get("diagnostics") or [service.diag("design", exc.code, exc.message)]
        if errs and attempt < REPAIRS:
            ask = (prompt + "\n\nYour last answer:\n" + json.dumps(got, ensure_ascii=False)
                   + "\n\nIts design has these problems (path: message — repair):\n"
                   + "\n".join(f"- {e.get('path')}: {e.get('message')}" + (f" — {e['repair']}" if e.get("repair") else "")
                               for e in errs[:30])
                   + "\n\nAnswer again with the whole corrected JSON object (the same form).")
            continue
        if res is None:
            # no preview could be made (an Agent of the design is not valid, the design is not one object …): the
            # problems and the design are kept, so the author sees them and can ask for a repair
            meta |= {"diagnostics": errs, "design": design if isinstance(design, dict) else None, "unrealised": True}
            await _close(ctx, session, msg_id, "done",
                                    reply or "Here is the design.", None, None, meta)
            return
        proposal = {"design": design, "base": info["base"], "baseDigest": service.digest_of(info["base"]),
                    "identities": res["identities"],
                    "agents": [{k: v for k, v in a.items() if a["change"] == "changed" or k not in ("revision", "definition")}
                               for a in res["agents"]],
                    "diagnostics": res["diagnostics"], "diff": res["diff"], "callers": res["callers"],
                    "users": res["users"], "valid": not errs, "live": live,
                    "target": info["targets"][0] if len(info["targets"]) == 1 else None, "targets": info["targets"],
                    "agent": {"provider": choice.get("provider"), "model": choice.get("model") or ""}}
        await _close(ctx, session, msg_id, "done", reply or "Here is the design.", None, proposal, meta)
        return


# --------------------------------------------------------------------------- apply / discard
def _proposal_row(db, actor: str, msg_id: str):
    row = db.execute("SELECT * FROM copilot_message WHERE msg_id=?", (msg_id,)).fetchone()
    if row is None or row["role"] == "author":
        raise missing("discussion message not found")
    t = _thread(db, actor, row["thread_id"], "edit")
    if row["proposal"] is None:
        raise conflict("this answer proposes no change", "no_proposal")
    return row, t


def apply(db, actor: str, msg_id: str, body: dict[str, Any]) -> dict[str, Any]:
    """Freeze the proposal's new and changed Agents and return the resolved workflow body for the Designer's working
    copy (`workflow`: that working copy now; it must be the proposal's base). `agents`: `live` (the agent
    and model that made it, when this host runs live workflow calls with it: the default then) or `local` (the
    project's local test Model: the default otherwise) for the Agents it creates. An applied
    proposal asked again on its base returns the same result (`replayed`) and freezes nothing: a lost reply, a
    failed refresh or an Undo before the graph was placed is recovered without a second set of Agents."""
    row, t = _proposal_row(db, actor, msg_id)
    now = _body_of(body.get("workflow"))

    def make():
        p = loads(row["proposal"])
        if service.digest_of(now) != p["baseDigest"]:
            raise conflict("the workflow changed since this proposal was made: ask the agent again (Regenerate)",
                           "stale_proposal")
        if row["proposal_status"] == "applied":
            done = (loads(row["meta"]) or {}).get("applied") or {}
            if "result" in done:
                return dict(done["result"], replayed=True)
        if row["proposal_status"] != "open":
            raise conflict(f"this proposal was {row['proposal_status']} already", "proposal_closed")
        # live or not is decided now, for this proposal's own agent and model (the host's setting may have changed
        # since the preview; another proposal of the discussion may come from another agent)
        agent = _proposal_agent(p, loads(row["meta"]) or {}, t)
        live = live_for(None, agent["provider"], agent["model"]) if agent else None
        mode = body.get("agents") or ("live" if live else "local")
        if mode not in ("live", "local"):
            raise bad("agents is live or local", location="agents")
        if mode == "live" and not live:
            raise conflict(f"{_live_reason((agent or {}).get('provider'))}: this proposal's new Agents can only use the "
                           "local test Model now (agents: local)", "live_off")
        res = realise(db, actor, t["project_id"], t["def_id"], p["design"], p["base"],
                      live if mode == "live" else None, p.get("identities"), p.get("targets") or p.get("target"))
        errs = service.errors_of(res["diagnostics"])
        if errs:
            raise rejected("the design has errors now: nothing was applied (ask the agent to fix them)", "invalid",
                           errs)
        out = {"message": msg_id, "body": res["body"], "agents": res["agents"], "diff": res["diff"],
               "diagnostics": res["diagnostics"], "callers": res["callers"], "users": res["users"]}
        db.execute("UPDATE copilot_message SET proposal_status='applied', meta=json_set(meta,'$.applied',json(?)) "
                   "WHERE msg_id=?", (service.canonical({"agents": [{"name": a["name"], "revision": a["revision"],
                                                                      "change": a["change"]} for a in res["agents"]],
                                                          "result": out}), msg_id))
        return out
    return service.receipt(db, actor, "discussion.apply:" + msg_id, body.get("requestId"),
                           {**service.strip_key(body), "workflow": service.digest_of(now)}, make)


def discard(db, actor: str, msg_id: str) -> dict[str, Any]:
    row, _ = _proposal_row(db, actor, msg_id)
    if row["proposal_status"] == "open":
        db.execute("UPDATE copilot_message SET proposal_status='discarded' WHERE msg_id=?", (msg_id,))
    return {"message": msg_id, "proposalStatus": "discarded" if row["proposal_status"] == "open" else row["proposal_status"]}
