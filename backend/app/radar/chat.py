"""AI Radar chats: a conversation with the agent about the radar's data (a folder chat of the primary wiki folder, out
of Chats, marked as a radar chat). Its agent works in the radar's data folder and answers from the fetched items and
the digests (e.g. "what happened in video generation this month?")."""

from __future__ import annotations

from typing import Any

from ..kv import kv_get, kv_put
from . import digest as dg
from . import reports as rp
from . import settings as st
from . import store

LIST_KEY = "radar_chats"


def _key(workspace_id: str, norm: str) -> str:
    return f"chat_radar:{workspace_id}:{norm}"


def radar_of(ctx: Any, workspace_id: str, norm: str) -> bool:
    return kv_get(ctx, _key(workspace_id, norm), None) is True


def mark(ctx: Any, workspace_id: str, norm: str) -> None:
    kv_put(ctx, _key(workspace_id, norm), True)
    rows = [x for x in kv_get(ctx, LIST_KEY, []) or [] if isinstance(x, dict)]
    rows.append({"workspace_id": workspace_id, "path": norm})
    kv_put(ctx, LIST_KEY, rows)


def listed(ctx: Any) -> list[dict[str, str]]:
    return [x for x in kv_get(ctx, LIST_KEY, []) or [] if isinstance(x, dict) and x.get("path") and x.get("workspace_id")]


def catalog(ctx: Any) -> str:
    days = store.days(ctx)
    daily = [d["day"] for d in store.digests(ctx, "daily")]
    weekly = [d["day"] for d in store.digests(ctx, "weekly")]
    reps = [r for r in rp.reports(ctx) if r.get("status") == "done"]
    out = [f"- Items: {f'{days[-1]} … {days[0]} ({len(days)} days)' if days else 'none yet'}.",
           f"- Daily digests: {f'{daily[-1]} … {daily[0]} ({len(daily)})' if daily else 'none yet'}.",
           "- Reports: " + ("; ".join(f"reports/{r['id']}.md = {r['label']}" for r in reps[:30]) if reps else "none yet") + "."]
    if weekly:
        out.append(f"- Weekly digests of before the reports (by their Monday): {', '.join(weekly[:30])}.")
    tr = [t for t in dg.trends(ctx)["topics"] if t["status"] != "steady"][:40]
    if tr:
        out.append("- Topics now (from the daily digests): " + "; ".join(f"{t['name']} ({t['status']})" for t in tr))
    return "\n".join(out)


def _library(ctx: Any) -> list[str]:
    """The papers / posts the user opened in the reader (their copies can be read: absolute paths)."""
    from .reader import library_files

    rows = library_files(ctx.settings.snapshots_dir)[:40]
    if not rows:
        return []
    return ["What the user opened in the app's reader lately (newest first; the copies are at these absolute paths):\n" + "\n".join(
        f"- {r.get('title') or r['url']} — {r['url']} — {r['file']}" for r in rows)]


def build_prompt(ctx: Any, *, question: str, prior: list[dict[str, str]] | None, brief: str | None = None, quote: str | None = None,
                 main: list[dict[str, str]] | None = None) -> str:
    cfg = st.load(ctx)
    root = st.data_dir(ctx)
    parts = [
        f"You are chatting with the user about what is new in AI / deep learning, using the AI Radar data folder that is your working "
        f"directory ({root}). This app fetches papers (arXiv, Hugging Face Daily Papers), trending models / datasets on Hugging Face, "
        "GitHub releases and new repositories, lab and engineering blogs and Hacker News every day, and writes a digest of each day "
        "(only what is new that day) and reports of a week, a month, a quarter or a year (the technical trends and creative ideas). "
        "Paths below are relative to it.",
        "Layout:\n"
        "- items/<YYYY-MM-DD>.json — the items first seen that day: a JSON list of {id, source, kind (paper, model, dataset, space, "
        "release, repo, blog, community), title, url, summary, authors, published, score (upvotes / likes / stars / points), tags}.\n"
        "- digests/daily/<YYYY-MM-DD>.md — the day's digest (+ .json: its topics with the ids of their items, the top stories).\n"
        "- reports/<id>.md — a report of a period (+ .json: its period, label and focus).",
        f"What exists now:\n{catalog(ctx)}",
        *_library(ctx),
        f"The user's interests:\n{cfg['interests']}",
        f"Today is {store.today(ctx)} (days are UTC+{int(cfg['timezone_offset'])}).",
        "How to work: answer from these files — the digests first, the items for details (search them with grep / jq for a topic, "
        "a lab, a model or an author). Say which days you used. Keep the links. You may read a paper or a post at its link to "
        "explain it in depth; say when you did. Do not modify or delete files in this folder unless the user explicitly asks.",
    ]
    if brief:
        parts.append(brief)
    if main:
        parts.append("The main conversation (context):")
        parts.extend(f"[{m['role']}] {m['content'][:6000]}" for m in main[-30:])
    if quote is not None:
        parts += ["The user selected this part of an answer and asks a side question about it:",
                  "\n".join(f"> {line}" for line in quote[:20000].splitlines() or [""])]
    if prior:
        parts.append("The conversation so far:" if quote is None else "The side discussion so far:")
        parts.extend(f"[{m['role']}] {m['content'][:6000]}" for m in prior[-40:])
    parts += ["User message:", question, "Instructions: answer the user in Markdown."]
    return "\n\n".join(parts)
