"""Local chats: a conversation with the agent about a folder or a file of Local files (any path on the server, or on a
machine of the Machines view).

A local chat is a folder chat (`.waw-chat/…`, a hidden-from-Chats document of the primary wiki folder, like trend
chats) marked with what it is about: kv `chat_local:<workspace id>:<chat path>` = {path, kind: folder|file, cwd,
machine?, wiki?}. Its agent works in `cwd` — the opened Local files folder holding the path (else the folder itself /
the file's folder) — reads the files to answer, and edits them only when asked. `wiki` (optional, changeable at any
time) is the id of a wiki folder of the window the agent searches and reads as its reference (read-only), as in PR
Development.

On a machine (`path` is `<machine>:/abs/path`, `cwd` the path there, `machine` its name) the turn runs the machine's
own agent CLI over ssh in `cwd`, as PR Development on a machine does: the wiki goes there as a read-only snapshot
(`<work_dir>/wiki/<folder id>`) and the window's skills as read-only copies; its sessions are the machine's.

A machine chat (machine_chat: the agent driving a machine of the Machines view) is the same record with `drive` and
`mode`; its turns go through turn_context / build_local_prompt here, which hand them over.
"""

from __future__ import annotations

import os
import posixpath
import shlex
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from .deps import AppContext, require_auth, require_auth_mutating
from .errors import ApiError, not_found
from .kv import kv_get, kv_put

router = APIRouter()
LIST_KEY = "local_chats"


def _key(workspace_id: str, norm: str) -> str:
    return f"chat_local:{workspace_id}:{norm}"


def local_of(ctx: Any, workspace_id: str, norm: str) -> dict[str, str] | None:
    """{path, kind, cwd} when the chat is about a Local files folder / file, else None."""
    v = kv_get(ctx, _key(workspace_id, norm), None)
    return v if isinstance(v, dict) and v.get("path") and v.get("cwd") else None


def _cwd_for(ctx: AppContext, p: Path, is_dir: bool) -> Path:
    """The opened Local files folder holding `p` (the innermost one), else the folder itself / the file's folder."""
    from .localfs import KEY

    best: Path | None = None
    for r in kv_get(ctx, KEY, []) or []:
        if not isinstance(r, str):
            continue
        root = Path(r)
        if (p == root or root in p.parents) and root.is_dir() and (best is None or len(str(root)) > len(str(best))):
            best = root
    return best or (p if is_dir else p.parent)


def _remote_cwd_for(ctx: AppContext, machine: str, p: str, is_dir: bool) -> str:
    """The same on a machine: its opened Local files folder holding `p`, else the folder itself / the file's folder."""
    from .localfs import KEY
    from .remotefs import split

    best: str | None = None
    for r in kv_get(ctx, KEY, []) or []:
        s = split(r) if isinstance(r, str) else None
        if not s or s[0] != machine:
            continue
        root = posixpath.normpath(s[1])
        if (p == root or p.startswith(root.rstrip("/") + "/")) and (best is None or len(root) > len(best)):
            best = root
    return best or (p if is_dir else posixpath.dirname(p) or "/")


def wiki_root(ctx: Any, about: dict[str, str]) -> str | None:
    """The folder of the chat's reference wiki, when it has one and that folder is open in the window."""
    wid = about.get("wiki")
    rt = ctx.workspaces.runtimes.get(wid) if wid and ctx.workspaces is not None else None
    return str(rt.root) if rt is not None else None


async def turn_context(ctx: Any, about: dict[str, str], refs: list[str] | None = None) -> tuple[str | None, dict[str, Any]]:
    """(the reference wiki folder as the agent sees it, job context additions) for a turn of a local chat. On a
    machine: the wiki's read-only snapshot there, the window's skills copied there, and the CLI run over ssh."""
    if about.get("drive"):  # a machine chat (Machines view)
        from .machine_chat import turn_context as drive_context

        return await drive_context(ctx, about, refs)
    root = wiki_root(ctx, about)
    machine = about.get("machine")
    if not machine:
        return root, {"_cwd": about["cwd"], "local_wiki": root}
    from .development.agent import sync_skills_to, sync_wiki_to, wiki_dir_on
    from .development.targets import TargetError, target_for
    from .skills import connected_folders

    try:
        t = target_for(ctx.settings.development, machine)
    except TargetError as exc:
        raise ApiError(400, exc.code, exc.message)
    wiki: str | None = None
    if root and about.get("wiki"):
        try:
            await sync_wiki_to(ctx, t, about["wiki"], Path(root), force=False)
            wiki = await wiki_dir_on(ctx, t, about["wiki"])
        except (ApiError, TargetError):
            wiki = None
    folders: list[Path] = [Path(root)] if root else []
    if ctx.workspaces is not None:
        folders += [rt.root for rt in ctx.workspaces.runtimes.values() if rt.root not in folders]
    folders += [p for p in [*map(Path, refs or []), *connected_folders(ctx.db)] if p not in folders]
    try:
        skill_map = await sync_skills_to(ctx, t, folders)
    except (ApiError, TargetError):
        skill_map = {}
    rex = t.remote_exec(about["cwd"])
    assert rex is not None
    return wiki, {"_cwd": about["cwd"], "local_wiki": wiki,
                  "_remote": {"ssh_prefix": rex.ssh_prefix, "bins": rex.bins, "cwd": rex.cwd, "machine": t.name, "pre": rex.pre,
                              "skill_map": skill_map, "skill_dirs": list(skill_map.values())}}


def _check_wiki(ctx: AppContext, wiki: str | None) -> str | None:
    if not wiki:
        return None
    assert ctx.workspaces is not None
    ctx.workspaces.get(wiki)  # 404 / 409 when it is not a folder of this window
    return wiki


class LocalChatIn(BaseModel):
    path: str = Field(min_length=1, max_length=4096)
    title: str = Field("", max_length=200)
    wiki: str | None = Field(None, max_length=200)  # a wiki folder of the window as the agent's reference


@router.post("/local/chats", status_code=201)
async def new_local_chat(body: LocalChatIn, ctx: AppContext = Depends(require_auth_mutating)):
    """A new, empty chat about a folder or a file of Local files (its document lives in the primary wiki folder)."""
    from .chats import chat_snapshot_path, new_chat
    from .localfs import _where

    fs, p = await _where(ctx, body.path)
    if ctx.workspaces is None:
        raise ApiError(409, "NO_WIKI", "no wiki folder is open")
    if fs is not None:
        kind = await fs.kind(p)
        if kind is None:
            raise not_found(f"{fs.name(p)} not found", "FILE_NOT_FOUND")
        about = {"path": fs.name(p), "kind": kind, "cwd": _remote_cwd_for(ctx, fs.machine, p, kind == "folder"), "machine": fs.machine}
        name = posixpath.basename(p.rstrip("/")) or p
    else:
        lp = Path(p)
        if not lp.exists():
            raise not_found(f"{p} not found", "FILE_NOT_FOUND")
        is_dir = lp.is_dir()
        about = {"path": p, "kind": "folder" if is_dir else "file", "cwd": str(_cwd_for(ctx, lp, is_dir))}
        name = lp.name or p
    wiki = _check_wiki(ctx, body.wiki)
    if wiki:
        about["wiki"] = wiki
    rt = ctx.workspaces.primary
    chat = new_chat(rt.docs, body.title.strip() or f"{name} · chat")
    snapshot = chat_snapshot_path(rt.docs.snapshots_dir, rt.id, chat["path"])
    assert snapshot is not None
    snapshot.write_text(f"# {chat['title']}\n\nAn open conversation with the agent about the {about['kind']} **{about['path']}** "
                        "(Local files). The agent reads the files there to answer, and edits them only when asked.\n", encoding="utf-8")
    kv_put(ctx, _key(rt.id, chat["path"]), about)
    rows = [x for x in kv_get(ctx, LIST_KEY, []) or [] if isinstance(x, dict)]
    rows.append({"workspace_id": rt.id, "path": chat["path"]})
    kv_put(ctx, LIST_KEY, rows)
    return {**chat, "workspace_id": rt.id, "about": about}


class LocalChatPatch(BaseModel):
    workspace_id: str = Field(min_length=1, max_length=200)
    path: str = Field(min_length=1, max_length=4096)
    wiki: str | None = Field(None, max_length=200)  # None / "": no reference wiki


@router.patch("/local/chats")
def update_local_chat(body: LocalChatPatch, ctx: AppContext = Depends(require_auth_mutating)):
    """Choose (or drop) the reference wiki of a local chat; its next turn uses it."""
    about = local_of(ctx, body.workspace_id, body.path)
    if about is None:
        raise not_found("local chat not found", "CHAT_NOT_FOUND")
    if ctx.workspaces is None:
        raise ApiError(409, "NO_WIKI", "no wiki folder is open")
    wiki = _check_wiki(ctx, body.wiki)
    about = {k: v for k, v in about.items() if k != "wiki"} | ({"wiki": wiki} if wiki else {})
    kv_put(ctx, _key(body.workspace_id, body.path), about)
    return {"about": about}


@router.get("/local/chats")
async def local_chats(path: str | None = Query(None, max_length=4096), ctx: AppContext = Depends(require_auth)):
    """Local chats, newest activity first: those about `path` (all of them without it)."""
    from .localfs import _abs
    from .remotefs import join, split

    want: str | None = None
    if path:
        s = split(path)
        if s and not s[1].startswith("~"):
            want = join(s[0], posixpath.normpath(s[1]))
        elif s:
            from .localfs import _where

            fs, p = await _where(ctx, path)
            assert fs is not None
            want = fs.name(p)
        else:
            want = str(_abs(path))
    return _list_chats(ctx, want)


def _list_chats(ctx: AppContext, want: str | None, list_key: str = LIST_KEY, drive: str | None = None) -> dict[str, Any]:
    """The chats of `list_key` (newest activity first): those about `want` (a path), or of the machine `drive`."""
    import datetime as dt

    from .chats import chat_snapshot_path, chat_title
    from .models import Document, Message, Thread

    out: list[dict[str, Any]] = []
    snaps = ctx.workspaces.primary.docs.snapshots_dir if ctx.workspaces else (ctx.documents.snapshots_dir if ctx.documents else None)
    with ctx.db.read() as s:
        for x in kv_get(ctx, list_key, []) or []:
            if not isinstance(x, dict) or not x.get("path") or not x.get("workspace_id"):
                continue
            about = local_of(ctx, x["workspace_id"], x["path"])
            if about is None or (want is not None and about["path"] != want) or (drive is not None and about.get("drive") != drive):
                continue
            d = s.query(Document).filter_by(workspace_id=x["workspace_id"], path=x["path"]).one_or_none()
            p = chat_snapshot_path(snaps, x["workspace_id"], x["path"]) if snaps else None
            if d is None or d.hidden or p is None or not p.is_file():
                continue
            threads = s.query(Thread).filter_by(document_id=d.id).all()
            n = s.query(Message).filter(Message.thread_id.in_([t.id for t in threads])).count() if threads else 0
            times = [t.updated_at for t in threads if t.updated_at] + ([d.created_at] if d.created_at else [])
            last = max(times) if times else None
            out.append({"path": d.path, "document_id": d.id, "workspace_id": x["workspace_id"], "title": chat_title(p.read_text(encoding="utf-8")),
                        "messages": n, "about": about,
                        "updated_at": (last if last.tzinfo else last.replace(tzinfo=dt.timezone.utc)).isoformat() if last else None})
    out.sort(key=lambda c: c["updated_at"] or "", reverse=True)
    return {"chats": out}


def _quoted(text: str) -> str:
    return "\n".join(f"> {line}" for line in text.splitlines() or [""])


def build_local_prompt(*, about: dict[str, str], question: str, prior: list[dict[str, str]] | None, extra: str | None = None,
                       brief: str | None = None, links: str | None = None, quote: str | None = None,
                       main: list[dict[str, str]] | None = None, wiki: str | None = None, drive: dict[str, Any] | None = None) -> str:
    """The prompt of a local chat's turn (`quote` + `main`: a side question about a part of an answer; `wiki`: the
    folder of its reference wiki; `drive`: a machine chat's turn, from turn_context)."""
    if drive is not None:
        from .machine_chat import build_prompt

        return build_prompt(drive=drive, question=question, prior=prior, extra=extra, brief=brief, links=links, quote=quote,
                            main=main, wiki=wiki)
    cwd, path, kind, machine = about["cwd"], about["path"], about["kind"], about.get("machine")
    if machine:  # `<machine>:/abs/path`: the agent runs on that machine and sees the path there
        path = path.split(":", 1)[1]
        rel = posixpath.relpath(path, cwd) if path != cwd else "."
    else:
        rel = os.path.relpath(path, cwd) if path != cwd else "."
    if path == cwd:
        focus = f"This conversation is about that whole folder ({path})."
    else:
        focus = (f"This conversation is about the {kind} `{rel}` (absolute: {path}): focus on it"
                 + (" and what it contains" if kind == "folder" else "") + ", and look at the rest of the folder when it helps.")
    where = f"the machine {machine!r} (you run there)" if machine else "their server"
    parts = [
        f"You are chatting with the user about files on {where}: the folder that is your working directory ({cwd}). " + focus,
        "Answer from the files: search and read them as needed, cite the files (and lines) you rely on"
        + (" (as links, see the end)" if links else " (paths)") + ", and say clearly when something is not in the files "
        "(then answer from general knowledge and mark it as such).",
    ]
    if wiki:
        parts.append(
            f"REFERENCE WIKI: the whole folder {wiki} is the user's wiki for these files (requirements, design decisions, "
            "conventions, background). For each question, search it for what is relevant (for example "
            f"`rg -n -i '<terms>' {shlex.quote(wiki)}`, then read the matching pages and the pages they link to) and use "
            "it together with the files. Cite the wiki pages you rely on like the files; when the files and the wiki "
            "disagree, point that out instead of silently picking one, and say when the wiki does not cover something. "
            "The wiki is read-only for you: never modify it, even when you edit the files.")
    if extra:
        parts.append(extra)
    if brief:
        parts.append(brief)
    if main:
        parts.append("The main conversation (context):")
        parts.extend(f"[{m['role']}] {m['content'][:6000]}" for m in main[-30:])
    if quote is not None:
        parts += ["The user selected this part of an answer and asks a side question about it:", _quoted(quote[:20000])]
    if prior:
        parts.append("The conversation so far:" if quote is None else "The side discussion so far:")
        parts.extend(f"[{m['role']}] {m['content'][:6000]}" for m in prior[-40:])
    parts += ["User message:" if quote is None else "User's side question:", question]
    if quote is not None:
        parts.append("Instructions: answer the side question, not the main conversation. Do not modify files unless this "
                     "message explicitly asks for a change.")
    else:
        parts.append("Instructions: answer the user in Markdown. Only modify files if this user message explicitly asks for a "
                     "change; then edit the files in place and summarize what changed. Do not ask for additional "
                     "confirmation beyond your own configured permission rules.")
    if links:
        parts.append(links)
    return "\n\n".join(parts)
