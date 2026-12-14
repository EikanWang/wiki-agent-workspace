"""Agent skills of the connected folders and projects.

Every app-driven turn should know the skills (`<skill>/SKILL.md` with `name` / `description` frontmatter) of all
folders open in the window and of the projects it works on (the development worktree, its source checkout, the
reference wiki, a PR's connected local checkout) — not only those of its working directory, which is all the agent
CLIs discover by themselves. Two mechanisms:

* OpenCode (CLI): the skill folders are added to its config for the turn (`OPENCODE_CONFIG_CONTENT`
  `{"skills": {"paths": [...]}}`, merged with any value already in the environment), so its skill tool has them.
* Every provider (also Codex and remote hosts): the prompt lists them (name, description, path of SKILL.md) with the
  instruction to read a matching SKILL.md before doing the task.

A chat (or the discussions of a wiki page) gets by default only the skills of its own folders (`own`: the folder or
file it is about and its project, the window's folder, the chat's reference folders); those of the other open and
connected folders are offered unticked. A choice is stored as kv `skills:<document id>` (`{"paths": [SKILL.md …]}`):
the turn then gets exactly the ticked skills, and the unticked ones its CLI would find by itself are turned off
(OpenCode: `skill` deny permissions in its config for the turn; Codex: `skills.config` entries disabled).
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

# where agent tools keep project skills (OpenCode, Claude Code, Codex / the shared .agents convention)
SKILL_DIRS = (".opencode/skills", ".opencode/skill", ".claude/skills", ".agents/skills", ".codex/skills")
MAX_SKILLS = 200
SKIP = {"node_modules", ".git", "__pycache__", ".venv"}
_FRONT = re.compile(r"^---\s*\n(.*?)\n---", re.S)


def _frontmatter(text: str) -> dict[str, str]:
    m = _FRONT.match(text)
    out: dict[str, str] = {}
    if not m:
        return out
    for line in m.group(1).splitlines():
        k, sep, v = line.partition(":")
        if sep and k.strip() in ("name", "description"):
            v = v.strip()
            if len(v) > 1 and v[0] == v[-1] == '"':
                try:
                    out[k.strip()] = str(json.loads(v))  # a double-quoted value (as the designer writes them)
                    continue
                except ValueError:
                    pass
            out[k.strip()] = v.strip("'\"")
    return out


def connected_folders(db: Any) -> list[Path]:
    """Folders connected to the app besides the open ones: every repository's connected local checkout (`local_repo:*`)
    and every PR repository's wiki. Not the reference folders (`context:*`): those belong to a chat, a wiki folder or a
    repository, and only the turns they apply to get their skills (`kv.reference_dirs`, the job's `_ref_folders`)."""
    from .models import GithubRepoWiki, KvSetting, Workspace

    out: list[Path] = []
    try:
        with db.read() as s:
            for row in s.query(KvSetting).filter(KvSetting.key.like("local_repo:%")).all():
                try:
                    v = json.loads(row.value)
                except ValueError:
                    continue
                vals = v if isinstance(v, list) else [v.get("path")] if isinstance(v, dict) else []
                out += [Path(x) for x in vals if isinstance(x, str) and x]
            for w in s.query(GithubRepoWiki).all():
                ws = s.get(Workspace, w.workspace_id)
                if ws is not None:
                    out.append(Path(ws.root_path))
    except Exception:  # pragma: no cover - never fail a turn over this
        return []
    return [p for p in out if p.is_dir()]


def _project_chain(folder: Path) -> list[Path]:
    """The folder and its parents up to its project root (the Git top level), like the agents' own lookup from their
    working directory: a wiki that is a sub-folder of a repository also gets the repository's skills."""
    chain = [folder]
    try:
        cur = folder.resolve()
    except OSError:
        return chain
    for parent in [cur, *cur.parents]:
        if parent != cur:
            chain.append(parent)
        if (parent / ".git").exists() or parent == Path.home() or parent.parent == parent:
            break
    if not any((p / ".git").exists() for p in chain):
        return [folder]  # not in a project: only the folder itself
    return chain


def skill_roots(folders: list[Path]) -> list[Path]:
    """Existing skill folders (`.opencode/skills` …) of the given folders and their project roots, deduplicated."""
    out: list[Path] = []
    seen: set[str] = set()
    for f in folders:
        for base in _project_chain(f):
            for d in SKILL_DIRS:
                p = base / d
                try:
                    if p.is_dir():
                        key = str(p.resolve())
                        if key not in seen:
                            seen.add(key)
                            out.append(p)
                except OSError:
                    continue
    return out


def discover(folders: list[Path]) -> list[dict[str, Any]]:
    """Skills of the folders: [{name, description, path (SKILL.md), folder}], first definition of a name wins."""
    return discover_in_roots(skill_roots(folders))


def discover_in_roots(roots: list[Path]) -> list[dict[str, Any]]:
    skills: list[dict[str, Any]] = []
    names: set[str] = set()
    for root in roots:
        files: list[Path] = []
        # every SKILL.md below the skills folder, at any depth (as OpenCode scans skills.paths)
        for dirpath, dirnames, filenames in os.walk(root, followlinks=True):
            dirnames[:] = sorted(d for d in dirnames if d not in SKIP)
            if "SKILL.md" in filenames:
                files.append(Path(dirpath) / "SKILL.md")
            if len(files) > MAX_SKILLS * 2:
                break
        for f in files:
            try:
                meta = _frontmatter(f.read_text("utf-8", "replace")[:4000])
            except OSError:
                continue
            name = meta.get("name") or f.parent.name
            if name in names:
                continue
            names.add(name)
            folder = str(root.parent.parent) if root.parent.name in (".opencode", ".claude", ".agents", ".codex") else str(root)
            skills.append({"name": name, "description": meta.get("description", "")[:400], "path": str(f), "folder": folder,
                           "root": str(root)})
            if len(skills) >= MAX_SKILLS:
                return skills
    return skills


def offered(own: list[Path], every: list[Path]) -> list[dict[str, Any]]:
    """The skills a chat can be given: those of its own folders first (`own`: True, ticked by default), then those of
    the other folders of `every` (the open and connected folders; first definition of a name wins)."""
    mine = {s["path"] for s in discover(own)}
    found = discover([*own, *[f for f in every if f not in own]])
    return [{**s, "own": s["path"] in mine} for s in found]


def ticked(skills: list[dict[str, Any]], chosen: list[str] | None) -> list[dict[str, Any]]:
    """The skills given: those chosen, else (None) those of the chat's own folders."""
    if chosen is None:
        return [s for s in skills if s["own"]]
    keep = set(chosen)
    return [s for s in skills if s["path"] in keep]


def skill_id(skill_md: str) -> str:
    """The id OpenCode gives a `<dir>/SKILL.md` skill: its folder's name."""
    return Path(skill_md).parent.name


def prompt_section(skills: list[dict[str, Any]], path_map: dict[str, str] | None = None, *, chosen: bool = False,
                   unchosen: list[dict[str, Any]] | None = None) -> str | None:
    """The prompt's skills list; `path_map` rewrites local folder prefixes to where the agent sees them (SSH hosts).
    `chosen`: the skills of a chat (its own folders' or those ticked for it); `unchosen`: skills its tools may still
    list that it must not use."""
    if not skills and not unchosen:
        return None
    lines = []
    for s in skills:
        p = s["path"]
        for local, remote in (path_map or {}).items():
            if p.startswith(local.rstrip("/") + "/"):
                p = remote.rstrip("/") + p[len(local.rstrip("/")):]
                break
        lines.append(f"- {s['name']}: {s['description'] or '(no description)'} — {p}")
    head = ("SKILLS chosen for this chat (in addition to your own)" if chosen else
            "SKILLS of the current folder and of every folder and project connected to this session (in addition to your own)")
    text = (head + ". Each entry is: name: description — path of its SKILL.md. When the task matches a skill, read "
            "its SKILL.md first and follow it (paths in it are relative to the skill's folder):\n" + "\n".join(lines)) if lines else ""
    if unchosen:
        text += ("\n\n" if text else "") + ("SKILLS NOT CHOSEN for this chat: do not load or follow them, even if your tools list them: "
                                            + ", ".join(f"{s['name']} ({s['path']})" for s in unchosen))
    return text


def file_sha(data: bytes) -> str:
    import hashlib

    return hashlib.sha256(data).hexdigest()


def write_skill_file(p: Path, text: str, base_sha256: str) -> str:
    """Save a SKILL.md only over the version it was read as (409 FILE_CHANGED otherwise), keeping its frontmatter;
    returns the new version's sha256."""
    from .errors import ApiError

    cur = file_sha(p.read_bytes())
    if cur != base_sha256:
        raise ApiError(409, "FILE_CHANGED", f"{p} changed on disk since it was opened; reload it", {"current_sha256": cur})
    if not _FRONT.match(text):
        raise ApiError(400, "NO_FRONTMATTER", "keep the --- name: / description: --- header at the top: the agent picks a "
                       "skill by its name and description")
    data = text.encode("utf-8")
    tmp = p.with_name(".SKILL.md.waw-tmp")
    try:
        tmp.write_bytes(data)
        tmp.chmod(p.stat().st_mode & 0o777)
        tmp.replace(p)
    except PermissionError:
        tmp.unlink(missing_ok=True)
        raise ApiError(403, "PERMISSION_DENIED", f"cannot write {p}")
    return file_sha(data)


def opencode_env(roots: list[Path], base: dict[str, str] | None = None, deny: list[str] | None = None,
                 v2: bool = True) -> dict[str, str]:
    """Environment for an `opencode run` whose config also loads these skill folders, and does not let the agent use
    the skills `deny` names (ids): a `skill` deny permission (V2 `permissions`, V1 `permission.skill`)."""
    env = dict(base if base is not None else os.environ)
    if not roots and not deny:
        return env
    cfg: dict[str, Any] = {}
    raw = env.get("OPENCODE_CONFIG_CONTENT")
    if raw:
        try:
            cfg = json.loads(raw)
            if not isinstance(cfg, dict):
                cfg = {}
        except ValueError:
            cfg = {}
    if roots:
        sk = cfg.get("skills") if isinstance(cfg.get("skills"), dict) else {}
        paths = [p for p in (sk.get("paths") or []) if isinstance(p, str)]
        for r in roots:
            if str(r) not in paths:
                paths.append(str(r))
        cfg["skills"] = {**sk, "paths": paths}
    ids = list(dict.fromkeys(deny or []))
    if ids and v2:
        rules = cfg.get("permissions") if isinstance(cfg.get("permissions"), list) else []
        cfg["permissions"] = [*rules, *({"action": "skill", "resource": i, "effect": "deny"} for i in ids)]
    elif ids:
        perm = cfg.get("permission")
        perm = dict(perm) if isinstance(perm, dict) else ({"*": perm} if isinstance(perm, str) else {})
        rule = perm.get("skill")
        rule = dict(rule) if isinstance(rule, dict) else ({"*": rule} if isinstance(rule, str) else {})
        perm["skill"] = {**rule, **{i: "deny" for i in ids}}
        cfg["permission"] = perm
    env["OPENCODE_CONFIG_CONTENT"] = json.dumps(cfg)
    return env


# ---------------------------------------------------------------------- what a discussion's agent gets

from fastapi import APIRouter, Depends, Query  # noqa: E402
from pydantic import BaseModel, Field  # noqa: E402

router = APIRouter()


KV = "skills:"
MAX_CHOSEN = MAX_SKILLS


def chat_choice(ctx: Any, doc_id: str) -> list[str] | None:
    """The skills chosen for a chat (or a wiki page's discussions); None: those of its own folders (the default)."""
    from .kv import kv_get

    v = kv_get(ctx, KV + doc_id, None)
    if not isinstance(v, dict) or not isinstance(v.get("paths"), list):
        return None
    return [p for p in v["paths"] if isinstance(p, str)]


def _listing(ctx: Any, doc_id: str | None) -> dict[str, Any]:
    """The skills offered to a turn of this folder (and of this document: the folder / file a chat is about, a PR's
    connected local checkout, the reference folders of its chat, repository and wiki folder), each `own` (of the chat's
    own folders) and `ticked` (given to its turns)."""
    extra: dict[str, Any] = {}
    supported = False
    if doc_id and ctx.documents is not None:
        from .annotations import ThreadService

        doc = ctx.documents.get_document(doc_id)
        svc = ThreadService(ctx)
        extra = {**svc._skill_ctx(doc), "_ref_folders": svc._refs(doc.path)}
        supported = svc.skills_choosable(doc)
    assert ctx.jobs is not None
    own = ctx.jobs.own_skill_folders(ctx.workspace_root, None, extra)
    every = ctx.jobs.skill_folders(ctx.workspace_root, None, extra)
    found = offered(own, every)
    chosen = chat_choice(ctx, doc_id) if doc_id and supported else None
    if doc_id and not supported:  # (PR Development, an agent on a machine: every folder's skills, as before)
        on = {s["path"] for s in found}
    else:
        on = {s["path"] for s in ticked(found, chosen)}
    return {"supported": supported, "skills": [{**s, "ticked": s["path"] in on} for s in found], "chosen": chosen,
            "folders": [str(f) for f in every], "own_folders": [str(f) for f in own]}


class ChoiceIn(BaseModel):
    doc_id: str = Field(min_length=1, max_length=36)
    paths: list[str] | None = Field(None, max_length=MAX_CHOSEN)  # None: back to the skills of the chat's own folders


def _route() -> None:
    from .deps import AppContext, require_auth, require_auth_mutating
    from .errors import ApiError

    @router.get("/agent-skills")
    def agent_skills_route(doc_id: str | None = Query(None, max_length=36), ctx: AppContext = Depends(require_auth)):
        """The skills an agent turn of this folder (or chat / document) gets, and those it can be given."""
        return _listing(ctx, doc_id)

    @router.put("/agent-skills")
    def put_agent_skills(body: ChoiceIn, ctx: AppContext = Depends(require_auth_mutating)):
        """Choose the skills of a chat (or of a wiki page's discussions); `paths` null goes back to the default."""
        from .kv import kv_put
        from .models import KvSetting

        cur = _listing(ctx, body.doc_id)
        if not cur["supported"]:
            raise ApiError(400, "SKILLS_UNSUPPORTED", "the skills can't be chosen here (PR Development, or the agent works "
                           "on a machine)")
        if body.paths is None:
            with ctx.db.write() as s:
                row = s.get(KvSetting, KV + body.doc_id)
                if row is not None:
                    s.delete(row)
        else:
            known = {s["path"] for s in cur["skills"]}
            bad = [p for p in body.paths if p not in known]
            if bad:
                raise ApiError(400, "INVALID_SKILL", f"{bad[0][:300]} is not a skill offered to this chat")
            kv_put(ctx, KV + body.doc_id, {"paths": list(dict.fromkeys(body.paths))})
        return _listing(ctx, body.doc_id)


_route()
