"""Categories of a project's definitions (`definition_category`, migration 016): the label a definition of any kind is
filed under in the project's Library. One category per definition, none by default; a category exists while a
definition of the project is filed under it. Setting, changing or clearing it is organisation only: it writes no
draft or revision, and no pin, release or run reads it.

A category is 1..64 characters of one line (inner whitespace collapsed). The spelling of a category the actor can
already see in the project is reused when another one differs only in case, so "drafts" files beside "Drafts"."""

from __future__ import annotations

from typing import Any

from . import service
from .service import bad

MAX = 64


def normalise(value: Any, location: str = "category") -> str | None:
    """The category `value` names (None: no category), or a 400 refusal."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise bad("category is a text or null", "invalid_category", location=location)
    text = " ".join(value.split())
    if not text:
        return None
    if len(text) > MAX or any(ord(c) < 32 or ord(c) == 127 for c in text):
        raise bad(f"a category is one line of at most {MAX} characters", "invalid_category", location=location)
    return text


def of_project(db, project: str) -> dict[str, str]:
    """The category of each filed definition of `project` (def_id -> category); none in a store before 016."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='definition_category'").fetchone():
        return {}
    return {r[0]: r[1] for r in db.execute("SELECT def_id,category FROM definition_category WHERE project_id=?",
                                           (project,))}


def _apply(db, actor: str, d: Any, category: str | None, hidden: set[str]) -> str | None:
    if category is None:
        db.execute("DELETE FROM definition_category WHERE def_id=?", (d["def_id"],))
        return None
    for def_id, known in of_project(db, d["project_id"]).items():
        if def_id not in hidden and known.casefold() == category.casefold():
            category = known
            break
    db.execute("INSERT INTO definition_category(def_id,project_id,category,set_by,set_seq) VALUES(?,?,?,?,?) "
               "ON CONFLICT(def_id) DO UPDATE SET category=excluded.category, set_by=excluded.set_by, "
               "set_seq=excluded.set_seq", (d["def_id"], d["project_id"], category, actor, service.tick(db)))
    return category


def set_category(db, actor: str, def_id: str, value: Any) -> dict[str, Any]:
    """File the definition under `value` (a new or an existing category of its project), or clear it (null or blank)."""
    from . import access
    d = service.definition(db, def_id)
    service.require_cap(db, actor, d["project_id"], "edit")
    access.require_visible(db, actor, d["project_id"], def_id)
    category = _apply(db, actor, d, normalise(value), access.hidden(db, actor, d["project_id"]))
    return {"definition": def_id, "category": category}


def restore(db, actor: str, def_id: str, value: Any) -> None:
    """An imported definition's category (`compose.import_project`); an unusable one is left out."""
    try:
        category = normalise(value)
    except Exception:
        return
    if category is not None:
        _apply(db, actor, service.definition(db, def_id), category, set())
