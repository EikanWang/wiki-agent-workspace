"""AGENTS.md components: versioned Markdown instruction files an Agent is given, in order, instead of those its agent
CLI would find by itself.

An `agentsmd` body is `{text, description?, scope, origin?}`: `scope` "project" — every Agent of the project that
inherits the project's instructions is given it — or "agent" (only the Agents that pick it); `origin` records the file
it was imported from (`{path, sha256}`). An Agent body chooses its files with the optional `agentsMd`
`{inherit, files: [revision …], isolate}`: the project-wide files first (pinned at their latest revision when the Agent
is saved, as a type is), then its own in the order chosen. `isolate` (default true) turns off the CLI's own AGENTS.md
discovery where the CLI allows it. Without `agentsMd` an Agent is given none and is not isolated (as before).
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from .. import instructions

SCOPES = ("project", "agent")
KEYS = {"inherit", "files", "isolate", "inherited"}


def _diag(path: str, code: str, message: str, severity: str = "error") -> dict[str, Any]:
    return {"path": path, "code": code, "message": message, "severity": severity}


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def body_problems(body: dict[str, Any]) -> list[dict[str, Any]]:
    """The problems of an AGENTS.md body."""
    out = []
    text = body.get("text")
    if not isinstance(text, str) or not text.strip():
        out.append(_diag("text", "empty_agents_md", "write the instructions (Markdown), or import an AGENTS.md file"))
    elif len(text.encode()) > instructions.MAX_FILE:
        out.append(_diag("text", "agents_md_too_large", f"an AGENTS.md file has at most {instructions.MAX_FILE // 1024} KB"))
    if body.get("scope", "agent") not in SCOPES:
        out.append(_diag("scope", "invalid_scope", "scope is project (every Agent that inherits it) or agent"))
    if body.get("description") is not None and not (isinstance(body["description"], str) and len(body["description"]) <= 500):
        out.append(_diag("description", "invalid_description", "the description is text of at most 500 characters"))
    o = body.get("origin")
    if o is not None and not (isinstance(o, dict) and isinstance(o.get("path"), str) and isinstance(o.get("sha256"), str)):
        out.append(_diag("origin", "invalid_origin", "origin is {path, sha256} of the imported file"))
    return out


def choice_problems(am: Any, where: str = "agentsMd") -> list[dict[str, Any]]:
    """The problems of the shape of an Agent's `agentsMd` choice (the pins are checked as pins)."""
    if am is None:
        return []
    if not isinstance(am, dict):
        return [_diag(where, "invalid_agents_md", "agentsMd is {inherit, files, isolate}")]
    out = []
    extra = sorted(set(am) - KEYS)
    if extra:
        out.append(_diag(f"{where}.{extra[0]}", "invalid_agents_md", "agentsMd has only inherit, files and isolate"))
    if "inherited" in am and not isinstance(am["inherited"], list):
        out.append(_diag(f"{where}.inherited", "invalid_agents_md", "inherited lists the project's AGENTS.md revisions"))
    for k in ("inherit", "isolate"):
        if k in am and not isinstance(am[k], bool):
            out.append(_diag(f"{where}.{k}", "invalid_agents_md", f"{k} is true or false"))
    files = am.get("files", [])
    if not isinstance(files, list):
        out.append(_diag(f"{where}.files", "invalid_agents_md", "files lists AGENTS.md revisions, in order"))
    elif len(files) > instructions.MAX_FILES:
        out.append(_diag(f"{where}.files", "too_many_agents_md", f"at most {instructions.MAX_FILES} AGENTS.md files"))
    elif len(set(map(json.dumps, files))) != len(files):
        out.append(_diag(f"{where}.files", "duplicate_agents_md", "each AGENTS.md file is chosen once"))
    return out


def isolates(body: dict[str, Any]) -> bool:
    """Whether an Agent's calls turn off the agent CLI's own AGENTS.md discovery (only when it chose its files)."""
    am = body.get("agentsMd")
    return isinstance(am, dict) and am.get("isolate", True) is not False


def order(ps: list[tuple[str, str]]) -> list[str]:
    """The AGENTS.md revisions an Agent's pins give it, in the order it is given them: the inherited project-wide
    files first, then its own in the order it chose them."""
    def at(prefix: str) -> list[str]:
        got = [(int(s[len(prefix):-1]), r) for s, r in ps if s.startswith(prefix) and s.endswith("]")]
        return [r for _, r in sorted(got)]
    return at("agentsMd.inherited[") + at("agentsMd.files[")


def files_of(db: Any, ps: list[tuple[str, str]]) -> list[dict[str, Any]]:
    """The AGENTS.md revisions pinned by an Agent's pins, in the order it is given them."""
    from . import release

    out = []
    inherited = {r for s, r in ps if s.startswith("agentsMd.inherited[")}
    for rid in order(ps):
        row = release._rev(db, rid)
        if row is None:
            continue
        b = json.loads(row["body"])
        text = b.get("text") if isinstance(b.get("text"), str) else ""
        out.append({"revision": rid, "definition": row["def_id"], "name": row["name"], "number": row["number"],
                    "scope": b.get("scope", "agent"), "inherited": rid in inherited, "text": text,
                    "bytes": len(text.encode()), "sha256": sha256(text)})
    return out


def total_problems(files: list[dict[str, Any]]) -> list[dict[str, Any]]:
    total = sum(f["bytes"] for f in files)
    if total > instructions.MAX_TOTAL:
        return [_diag("agentsMd", "agents_md_too_large", f"the AGENTS.md files of an Agent have at most "
                      f"{instructions.MAX_TOTAL // 1024} KB together ({total // 1024} KB chosen)")]
    if len(files) > instructions.MAX_FILES:
        return [_diag("agentsMd", "too_many_agents_md", f"an Agent is given at most {instructions.MAX_FILES} AGENTS.md files")]
    return []


def warnings(cli: str | None, isolate: bool, *, mode: str | None = "cli", remote: bool = False) -> list[dict[str, Any]]:
    """What the agent CLI `cli` (None: the Model is not an agent CLI) still loads by itself when an Agent is given its
    AGENTS.md files."""
    if not cli:
        return []
    if not isolate:
        return [_diag("agentsMd.isolate", "not_isolated", f"{cli} also loads the AGENTS.md files it finds by itself "
                      "(isolation is off)", "warning")]
    lim = instructions.limits(cli, mode, remote)
    out = [_diag("agentsMd.isolate", "isolation_limited", lim, "warning")] if lim else []
    if not remote:  # where a run goes is chosen at launch
        out.append(_diag("agentsMd.isolate", "isolation_remote", "a run launched on a machine: the agent CLI there "
                         "also loads the AGENTS.md files it finds on the machine (they cannot be turned off)", "info"))
    return out



def preview(db: Any, actor: str, project: str, body: dict[str, Any]) -> dict[str, Any]:
    """The AGENTS.md files an Agent is given, in order, with their text and the system prompt's part they make:
    of a frozen Agent revision (`revision`: its pinned files; `stale` when the project-wide files changed since), else
    of the choice being edited (`agentsMd`, pinned as a save would pin it). `cli`: the agent CLI of the Model
    (`model`, else the revision's), which the route turns into the isolation warnings."""
    from . import release, service

    service.require_cap(db, actor, project, "read")
    rev = body.get("revision")
    if rev is not None:
        row = service._project_rev(db, project, rev, "agent")
        if row is None:
            raise service.missing("agent revision not found")
        ab = json.loads(row["body"])
        choice = ab.get("agentsMd")
        ps = release._pins(db, row["rev_id"])
        stale = bool(isinstance(choice, dict) and choice.get("inherit")
                     and (choice.get("inherited") or []) != service.inherited_agentsmd(db, project, ab))
        model = body.get("model") or ab.get("model")
    else:
        choice = body.get("agentsMd")
        diags = choice_problems(choice)
        if service.errors_of(diags):
            raise service.rejected("the AGENTS.md choice has errors", "invalid", diags)
        b = service.with_inherited(db, project, "agent", {"agentsMd": choice}) if isinstance(choice, dict) else {}
        ps, probs = service.pins(db, project, "agent", b)
        diags = [p for p in probs if p["path"].startswith("agentsMd")]
        stale, model = False, body.get("model")
    files = files_of(db, ps) if isinstance(choice, dict) else []
    out = total_problems(files) + ([] if rev is not None else diags)
    if stale:
        out.append(_diag("agentsMd.inherited", "stale_agents_md", "the project's AGENTS.md files changed since this "
                         "revision was frozen: apply the Agent again to give it the current ones", "warning"))
    m = service._project_rev(db, project, model, "model")
    mb = json.loads(m["body"]) if m is not None else {}
    from .impls import hostcli
    cli = (mb.get("settings") or {}).get("provider") if mb.get("provider") == hostcli.REF else None
    lm = body.get("liveModel")  # a live Model chosen in the inspector, not applied yet: its CLI is the one asked
    if isinstance(lm, dict) and isinstance(lm.get("provider"), str) and lm["provider"]:
        cli = lm["provider"]
    chosen = isinstance(choice, dict)
    return {"chosen": chosen, "inherit": bool(chosen and choice.get("inherit")), "isolate": chosen and isolates({"agentsMd": choice}),
            "files": files, "bytes": sum(f["bytes"] for f in files), "stale": stale, "cli": cli,
            "prompt": instructions.files_section([(f"{f['name']} r{f['number']}", f["text"]) for f in files]) if files else "",
            "diagnostics": out, "limits": {"files": instructions.MAX_FILES, "file": instructions.MAX_FILE,
                                          "total": instructions.MAX_TOTAL}}


def project_files(db: Any, actor: str, project: str) -> list[dict[str, Any]]:
    """The project-wide AGENTS.md files an Agent that inherits them is given now, in order."""
    from . import service

    service.require_cap(db, actor, project, "read")
    return files_of(db, [(f"agentsMd.inherited[{i}]", r) for i, (_, r) in enumerate(service.project_agentsmd(db, project))])


def read_host_file(path: str) -> dict[str, Any]:
    """The text of a Markdown instruction file on this host (an AGENTS.md / CLAUDE.md …) and where it came from."""
    from pathlib import Path

    from ..errors import ApiError

    p = instructions.check_files([path])
    if not p:
        raise ApiError(400, "INVALID_AGENTS_MD", "give an instruction file's absolute path (a Markdown file)")
    try:
        with Path(p[0]).open("rb") as fh:
            data = fh.read(instructions.MAX_FILE + 1)  # never more than the limit and one byte
    except OSError as exc:
        raise ApiError(400, "agents_md_unreadable", f"{p[0]} could not be read: {exc.strerror or exc}",
                       {"diagnostics": [_diag("path", "agents_md_unreadable", f"{p[0]} could not be read")]}) from None
    if len(data) > instructions.MAX_FILE:
        raise ApiError(400, "agents_md_too_large", f"{p[0]} has more than {instructions.MAX_FILE // 1024} KB: an "
                       f"AGENTS.md file has at most {instructions.MAX_FILE // 1024} KB",
                       {"diagnostics": [_diag("path", "agents_md_too_large", "the file is too large")]})
    text = data.decode("utf-8", "replace")
    return {"text": text, "origin": {"path": p[0], "sha256": sha256(text)}}
