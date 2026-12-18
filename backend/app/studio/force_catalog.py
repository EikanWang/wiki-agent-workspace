"""Task Forces: a project's library of worker templates and the forces built from them (`force_catalog` row).

A template pins a Studio Role revision (its title is the worker's role) and a frozen project workflow revision that
takes one Text input (`task`, `question` or `objective`, optionally `evidence`) and ends with a text answer, the
same shape a discussion answerer has (`discussions.py`). A force arranges pools of worker slots under a manager
template. The library is saved whole, checked against the generation the client read; a launch takes an independent
snapshot of one force and the templates it uses, its pins checked again.

A pool may name up to MAX_TARGETS `targets` {id, repo, revision?}: local Git checkouts (top folder, absolute path)
and a branch, tag or commit in each (HEAD by default), checked when saved. The library keeps them as given and never
holds a commit; a launch snapshot freezes `repo` as the canonical checkout path (symlinks resolved, first) and adds
`commit`, the SHA the revision names then in that checkout. A pool with targets runs on this server only: none of
its slots may bind a machine resource or use a workflow assigned to a machine.
"""

from __future__ import annotations

import copy
import json
import os
import re
from typing import Any

from . import force_flow, force_resources as fr, release, service, sources as src
from ..errors import ApiError
from .release import canonical
from .service import bad, conflict, forbidden, missing, rejected

MAINS = ("task", "question", "objective")
EVIDENCE = "evidence"
WORKSPACES = ("scratch", "shared", "worktree")
ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
SLOT = re.compile(r"[1-9][0-9]{0,1}")
MAX_NAME, MAX_INSTRUCTIONS = 100, 8000
MAX_TEMPLATES, MAX_FORCES, MAX_POOLS = 200, 100, 64
MAX_POOL, MAX_SLOTS, MAX_DEPTH, MAX_TARGETS = 32, 64, 6, 16
MAX_FORCE_TARGETS = 64  # the planner and idea agent keep all selectable IDs in their bounded briefs
REVISION = re.compile(r"[A-Za-z0-9_./@{}~^+-]{1,256}")
LIMITS = {"concurrency": (1, 32), "budget": (1, service.MAX_BUDGET), "maxTasks": (1, 128), "maxAttempts": (1, 5)}


# ====================================================================== stored library
def _stored(db, project: str) -> tuple[int, dict[str, Any]]:
    row = db.execute("SELECT generation, body FROM force_catalog WHERE project_id=?", (project,)).fetchone()
    if row is None:
        return 0, {"templates": [], "forces": [], "roleResources": {}}
    body = json.loads(row["body"]) if row["body"] else {}
    return row["generation"], {"templates": body.get("templates") or [], "forces": body.get("forces") or [],
                               "roleResources": body.get("roleResources") or {}}


# ====================================================================== pinnable revisions
def workflow_ports(body: Any) -> list[str] | None:
    """The input ports of a workflow body a force can run (main first, then evidence), None for any other."""
    if not isinstance(body, dict) or not isinstance(body.get("data"), dict) or not isinstance(body.get("nodes"), dict):
        return None
    ports = {d["input"]: d.get("type") for d in body["data"].values() if isinstance(d, dict) and "input" in d}
    mains = [p for p in MAINS if p in ports]
    if len(mains) != 1 or set(ports) - {mains[0], EVIDENCE} or any(t != "Text" for t in ports.values()):
        return None
    ends = [n.get("handler") for n in body["nodes"].values() if isinstance(n, dict) and n.get("kind") == "end"]
    if not ends or not set(ends) <= {"core.text-end@1", *release.DOCUMENT_ENDS}:
        return None
    return mains + ([EVIDENCE] if EVIDENCE in ports else [])


def _choices(db, actor: str, project: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, str]]:
    """The role revisions and runnable workflow revisions of the project the actor sees, and each role's title."""
    roles, workflows, titles = [], [], {}
    for item in service.catalog(db, actor, project, kind="role"):
        for r in item["revisions"]:
            roles.append({"revision": r["revision"], "name": item["name"], "number": r["number"]})
            body = service.get_revision(db, actor, r["revision"])["body"] or {}
            title = body.get("title") if isinstance(body.get("title"), str) else ""
            titles[r["revision"]] = title.strip() or item["name"]
    for item in service.catalog(db, actor, project, kind="workflow"):
        for r in item["revisions"]:
            if workflow_ports(service.get_revision(db, actor, r["revision"])["body"]) is not None:
                workflows.append({"revision": r["revision"], "name": item["name"], "number": r["number"]})
    return roles, workflows, titles


def _sources(db, actor: str, project: str) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """The frozen Source revisions of the project the actor sees, and each one's body."""
    choices, bodies = [], {}
    for item in service.catalog(db, actor, project, kind="source"):
        for r in item["revisions"]:
            choices.append({"revision": r["revision"], "name": item["name"], "number": r["number"]})
            bodies[r["revision"]] = service.get_revision(db, actor, r["revision"])["body"] or {}
    return choices, bodies


def _on_machine(db, rev: str) -> bool:
    return db.execute("SELECT 1 FROM workflow_machine wm JOIN revision r ON r.def_id=wm.def_id WHERE r.rev_id=?",
                      (rev,)).fetchone() is not None


def ports(db, actor: str, project: str, revision: Any) -> list[str]:
    """The input names a launch of workflow `revision` takes: the main Text input, then `evidence` when it has one."""
    if not isinstance(revision, str):
        raise bad("revision is a workflow revision id", location="revision")
    rev = service.get_revision(db, actor, revision)
    if rev["project"] != project or rev["kind"] != "workflow":
        raise missing("workflow revision not found in this project")
    got = workflow_ports(rev["body"])
    if got is None:
        raise rejected(f"{rev['name']} r{rev['number']} does not take one Text task and return text",
                       "force_workflow_unsupported")
    return got


# ====================================================================== validation
def _text(v: Any, where: str, limit: int, empty: bool = False) -> str:
    if not isinstance(v, str) or len(v) > limit or (not empty and not v.strip()):
        raise bad(f"{where} is {'up to' if empty else '1 to'} {limit} characters", location=where)
    return v if empty else v.strip()


def _id(v: Any, where: str) -> str:
    if not (isinstance(v, str) and ID.fullmatch(v)):
        raise bad(f"{where} is 1-64 letters, digits, '-' or '_'", "invalid_id", location=where)
    return v


def _int(v: Any, where: str, lo: int, hi: int) -> int:
    if type(v) is not int or not lo <= v <= hi:
        raise bad(f"{where} is a whole number {lo}..{hi}", location=where)
    return v


def _list(v: Any, where: str, limit: int) -> list[Any]:
    if not isinstance(v, list) or len(v) > limit:
        raise bad(f"{where} is a list of at most {limit}", location=where)
    return v


def _repo_path(v: Any, where: str) -> str:
    if not (isinstance(v, str) and v.startswith("/") and "\0" not in v and len(v) <= 1024
            and os.path.normpath(v) == v):
        raise bad("repo is the absolute path of a local Git checkout", "invalid_repo", location=where)
    return v


def _repo(v: Any, where: str, *, require_head: bool = True) -> str:
    from .force_runner import _checkout, _git
    _repo_path(v, where)
    try:
        repo = _checkout(v)
        if require_head:
            _git(["rev-parse", "--verify", "--quiet", "HEAD^{commit}"], repo)
    except ApiError as exc:
        raise rejected(f"{v} is not the top folder of a local Git checkout with a commit ({exc.message})",
                       "repo_not_git", location=where) from None
    return str(repo)


def _ref(v: Any, where: str, templates: Any) -> str:
    if not (isinstance(v, str) and ID.fullmatch(v)):
        raise bad(f"{where} is a template id", "invalid_id", location=where)
    if v not in templates:
        raise rejected(f"{where} is not a template of the library", "unknown_template", location=where)
    return v


def _template(t: Any, at: str) -> dict[str, Any]:
    if not isinstance(t, dict):
        raise bad(f"{at} is an object", location=at)
    out = {"id": _id(t.get("id"), f"{at}.id"), "name": _text(t.get("name"), f"{at}.name", MAX_NAME)}
    for k in ("role", "workflow"):
        if not (isinstance(t.get(k), str) and t[k]):
            raise bad(f"{at}.{k} is a {k} revision", location=f"{at}.{k}")
        out[k] = t[k]
    out["instructions"] = _text(t.get("instructions", ""), f"{at}.instructions", MAX_INSTRUCTIONS, empty=True)
    if not (isinstance(t.get("workspace"), str) and t["workspace"] in WORKSPACES):
        raise bad(f"{at}.workspace is one of {', '.join(WORKSPACES)}", location=f"{at}.workspace")
    out["workspace"] = t["workspace"]
    if out["workspace"] == "worktree":
        out["repo"] = t.get("repo")  # checked with the pins (`_check_pins`)
    if t.get("resources") is not None:
        resources = fr.override(t["resources"], f"{at}.resources")
        if resources:
            out["resources"] = resources
    return out


def _pool(p: Any, at: str, templates: set[str]) -> dict[str, Any]:
    if not isinstance(p, dict):
        raise bad(f"{at} is an object", location=at)
    out = {"id": _id(p.get("id"), f"{at}.id"), "name": _text(p.get("name"), f"{at}.name", MAX_NAME)}
    out["template"] = _ref(p.get("template"), f"{at}.template", templates)
    out["max"] = _int(p.get("max"), f"{at}.max", 1, MAX_POOL)
    out["min"] = _int(p.get("min"), f"{at}.min", 0, out["max"])
    out["concurrency"] = _int(p.get("concurrency"), f"{at}.concurrency", 1, out["max"])
    if p.get("reportsTo") is not None:
        out["reportsTo"] = _id(p["reportsTo"], f"{at}.reportsTo")
    overrides = p.get("overrides", {})
    if not isinstance(overrides, dict):
        raise bad(f"{at}.overrides maps a slot number to a template", location=f"{at}.overrides")
    fixed = {}
    for slot, tid in sorted(overrides.items(), key=lambda kv: str(kv[0])):
        where = f"{at}.overrides.{slot}"
        if not (isinstance(slot, str) and SLOT.fullmatch(slot) and int(slot) <= out["max"]):
            raise bad(f"{where}: a slot is 1..{out['max']}", location=where)
        _ref(tid, where, templates)
        if tid != out["template"]:
            fixed[slot] = tid
    if fixed:
        out["overrides"] = dict(sorted(fixed.items(), key=lambda kv: int(kv[0])))
    if p.get("slotResources") is not None:
        slots = fr.slot_resources(p["slotResources"], f"{at}.slotResources", out["max"])
        if slots:
            out["slotResources"] = slots
    if p.get("targets") is not None:
        targets = [_target(t, f"{at}.targets.{i}")
                   for i, t in enumerate(_list(p["targets"], f"{at}.targets", MAX_TARGETS))]
        if len({t["id"] for t in targets}) != len(targets):
            raise rejected("target ids are unique within a pool", "duplicate_id", location=f"{at}.targets")
        if targets:
            out["targets"] = targets
    return out


def _target(t: Any, at: str) -> dict[str, Any]:
    """A pool target {id, repo, revision?} as the library keeps it: the commit is resolved at launch only."""
    if not isinstance(t, dict):
        raise bad(f"{at} is an object", location=at)
    if set(t) - {"id", "repo", "revision"}:
        raise bad(f"{at} has only id, repo and revision (the commit is resolved at launch)", location=at)
    out = {"id": _id(t.get("id"), f"{at}.id")}
    out["repo"] = _repo_path(t.get("repo"), f"{at}.repo")
    if t.get("revision") is not None:
        rev = t["revision"]
        if not (isinstance(rev, str) and REVISION.fullmatch(rev) and not rev.startswith("-") and ".." not in rev
                and not rev.endswith(".lock")):
            raise bad(f"{at}.revision is a branch, tag or commit of the checkout", "invalid_revision",
                      location=f"{at}.revision")
        out["revision"] = rev
    return out


def _commit(t: dict[str, Any], at: str) -> tuple[str, str]:
    """The canonical checkout path of target `t` (symlinks resolved, first) and the commit its revision (HEAD by
    default) names now in that checkout."""
    from .force_runner import _git

    repo = _repo(t["repo"], f"{at}.repo", require_head=False)
    rev = t.get("revision", "HEAD")
    try:
        sha = _git(["rev-parse", "--verify", "--quiet", "--end-of-options", f"{rev}^{{commit}}"], repo)
    except ApiError:
        sha = ""
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", sha):
        raise rejected(f"{rev} is not a commit of {repo}", "revision_unknown", location=f"{at}.revision")
    return repo, sha


def _check_targets(db, lib: dict[str, Any], by_id: dict[str, dict[str, Any]], force: dict[str, Any],
                   at: str) -> None:
    """A pool with targets runs every slot on this server: no machine resource, no workflow assigned to a machine."""
    for i, p in enumerate(force["pools"]):
        if not p.get("targets"):
            continue
        for n in range(1, p["max"] + 1):
            t = by_id[p.get("overrides", {}).get(str(n), p["template"])]
            if _on_machine(db, t["workflow"]) or any(r.get("machine") for r in fr.effective(lib, t, p, n)):
                raise rejected(f"{p['name']}: a pool with targets works on this server only, but slot {n} runs on "
                               "a machine", "target_remote", location=f"{at}.pools.{i}.targets")


def _force(f: Any, at: str, templates: dict[str, dict[str, Any]]) -> dict[str, Any]:
    if not isinstance(f, dict):
        raise bad(f"{at} is an object", location=at)
    out = {"id": _id(f.get("id"), f"{at}.id"), "name": _text(f.get("name"), f"{at}.name", MAX_NAME),
           "version": _int(f.get("version", 0), f"{at}.version", 0, 2 ** 31)}
    manager = _ref(f.get("manager"), f"{at}.manager", templates)
    if templates[manager]["workspace"] != "scratch":
        raise rejected("the manager's template works in a scratch folder", "manager_workspace",
                       location=f"{at}.manager")
    out["manager"] = manager
    raw = _list(f.get("pools"), f"{at}.pools", MAX_POOLS)
    if not raw:
        raise rejected("a force has at least one pool of workers", "no_pools", location=f"{at}.pools")
    pools = [_pool(p, f"{at}.pools.{i}", set(templates)) for i, p in enumerate(raw)]
    by_id = {p["id"]: p for p in pools}
    if len(by_id) != len(pools):
        raise rejected("pool ids are unique within a force", "duplicate_id", location=f"{at}.pools")
    if sum(len(p.get("targets", [])) for p in pools) > MAX_FORCE_TARGETS:
        raise rejected(f"a force has at most {MAX_FORCE_TARGETS} repository targets", "too_many_targets",
                       location=f"{at}.pools")
    if sum(p["max"] for p in pools) > MAX_SLOTS:
        raise rejected(f"a force has at most {MAX_SLOTS} worker slots", "too_many_slots", location=f"{at}.pools")
    for i, p in enumerate(pools):
        seen, cur = {p["id"]}, p
        while cur.get("reportsTo") is not None:
            parent = by_id.get(cur["reportsTo"])
            where = f"{at}.pools.{i}.reportsTo"
            if parent is None:
                raise rejected(f"{cur['id']} reports to an unknown pool", "unknown_pool", location=where)
            if parent["id"] in seen:
                raise rejected(f"{p['id']} is in a reporting cycle", "reporting_cycle", location=where)
            seen.add(parent["id"])
            if len(seen) > MAX_DEPTH:
                raise rejected(f"the reporting chain of {p['id']} is deeper than {MAX_DEPTH}", "too_deep",
                               location=where)
            cur = parent
    out["pools"] = pools
    for k, (lo, hi) in LIMITS.items():
        out[k] = _int(f.get(k), f"{at}.{k}", lo, hi)
    for k in ("review", "failFast"):
        if not isinstance(f.get(k), bool):
            raise bad(f"{at}.{k} is true or false", location=f"{at}.{k}")
        out[k] = f[k]
    for k in ("orchestration", "stages"):
        if k in f:
            out[k] = f[k]
    force_flow.validate(out, at)
    return out


def _library(body: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    templates = [_template(t, f"templates.{i}")
                 for i, t in enumerate(_list(body.get("templates"), "templates", MAX_TEMPLATES))]
    by_id = {t["id"]: t for t in templates}
    if len(by_id) != len(templates):
        raise rejected("template ids are unique", "duplicate_id", location="templates")
    forces = [_force(f, f"forces.{i}", by_id) for i, f in enumerate(_list(body.get("forces"), "forces", MAX_FORCES))]
    if len({f["id"] for f in forces}) != len(forces):
        raise rejected("force ids are unique", "duplicate_id", location="forces")
    return templates, forces


def _check_pins(db, t: dict[str, Any], at: str, roles: set[str], workflows: set[str], *,
                check_repo: bool = True) -> None:
    if t["role"] not in roles:
        raise rejected(f"{t['name']}: the role is not a Role revision of this project", "role_unavailable",
                       location=f"{at}.role")
    if t["workflow"] not in workflows:
        raise rejected(f"{t['name']}: the workflow is not a frozen workflow of this project that takes one Text "
                       "task and returns text", "workflow_unavailable", location=f"{at}.workflow")
    if t["workspace"] != "scratch" and _on_machine(db, t["workflow"]):
        raise rejected(f"{t['name']}: a workflow assigned to a machine works in a scratch folder only",
                       "machine_workspace", location=f"{at}.workspace")
    if check_repo and t["workspace"] == "worktree":
        _repo(t.get("repo"), f"{at}.repo")


def _check_sources(refs: list[tuple[str, str, str]], bodies: dict[str, dict[str, Any]]) -> None:
    """Each (source revision, path, where) names a Source revision of the project whose filters show the path."""
    for rev, path, at in refs:
        if rev not in bodies:
            raise rejected(f"{at}: the source is not a Source revision of this project", "source_unavailable",
                           location=at)
        if not src.selected(bodies[rev], path):
            raise rejected(f"{at}: {path} is not a file the source's include and exclude patterns show",
                           "source_file_hidden", location=at)


def _worker_refs(lib: dict[str, Any], by_id: dict[str, dict[str, Any]], force: dict[str, Any],
                 at: str, *, launching: bool = False) -> list[tuple[str, str, str]]:
    """Check each worker's bounds. Save validates newly defined bindings by layer; launch validates
    only files actually assigned to the manager and worker slots after exclusions."""
    refs = []
    manager = fr.check(lib, by_id[force["manager"]], f"{at}.manager")
    if launching:
        refs.extend((s, path, f"{at}.manager") for s, path in fr.source_refs(manager))
    for i, p in enumerate(force["pools"]):
        for n in range(1, p["max"] + 1):
            t = by_id[p.get("overrides", {}).get(str(n), p["template"])]
            where = f"{at}.pools.{i}.slotResources.{n}"
            items = fr.check(lib, t, where, p, n)
            if not launching:
                items = p.get("slotResources", {}).get(str(n), {}).get("add", [])
            refs.extend((s, path, where) for s, path in fr.source_refs(items))
    return refs


def _used(force: dict[str, Any]) -> list[str]:
    ids = [force["manager"]]
    for p in force["pools"]:
        ids += [p["template"], *p.get("overrides", {}).values()]
    return list(dict.fromkeys(ids))


# ====================================================================== API
def catalog(db, actor: str, project: str) -> dict[str, Any]:
    service.require_cap(db, actor, project, "read")
    roles, workflows, _ = _choices(db, actor, project)
    choices, _ = _sources(db, actor, project)
    generation, body = _stored(db, project)
    return {"roles": roles, "workflows": workflows, "sources": choices, "templates": body["templates"],
            "forces": body["forces"], "roleResources": body["roleResources"], "generation": generation}


def remember_team(db, project, team):
    row = db.execute('SELECT body FROM force_catalog WHERE project_id=?', (project,)).fetchone()
    body = json.loads(row[0]) if row and row[0] else {}
    body['issuedTeams'] = sorted(set(body.get('issuedTeams', ())) | {team})
    db.execute('INSERT INTO force_catalog(project_id,generation,body) VALUES(?,1,?) '
               'ON CONFLICT(project_id) DO UPDATE SET body=excluded.body', (project, canonical(body)))


def save(db, actor: str, project: str, body: Any, *, issued: str | None = None) -> dict[str, Any]:
    """Replace the library with `body.templates` and `body.forces` when `body.generation` is the stored one. A force
    whose content changed gets the next version; an unchanged one keeps its version."""
    service.require_cap(db, actor, project, "edit")
    if not isinstance(body, dict):
        raise bad("body must be an object")

    def make():
        generation, stored = _stored(db, project)
        if type(body.get("generation")) is not int:
            raise bad("generation is the generation of the library read", location="generation")
        if body["generation"] != generation:
            raise conflict("The task forces were changed elsewhere. Reload them and apply your edits again.",
                           "stale_generation", generation=generation)
        templates, forces = _library(body)
        # a client that leaves roleResources out keeps the stored defaults
        role_res = (fr.role_resources(body["roleResources"]) if body.get("roleResources") is not None
                    else stored["roleResources"])
        roles, workflows, _ = _choices(db, actor, project)
        role_ids, wf_ids = {r["revision"] for r in roles}, {w["revision"] for w in workflows}
        _, source_bodies = _sources(db, actor, project)
        refs: list[tuple[str, str, str]] = []
        for rev, items in role_res.items():
            if stored["roleResources"].get(rev) != items:  # an unchanged entry is checked again at launch
                if rev not in role_ids:
                    raise rejected("roleResources: a key is not a Role revision of this project", "role_unavailable",
                                   location=f"roleResources.{rev}")
                refs += [(s, p, f"roleResources.{rev}") for s, p in fr.source_refs(items)]
        lib = {"roleResources": role_res}
        before = {t["id"]: t for t in stored["templates"]}
        for i, t in enumerate(templates):
            fr.check(lib, t, f"templates.{i}.resources")
            if before.get(t["id"]) != t:  # an unchanged template is checked again at launch
                if t["workspace"] == "worktree" and actor != service.OWNER:
                    raise forbidden("only the owner sets a template's repository")
                _check_pins(db, t, f"templates.{i}", role_ids, wf_ids)
                refs += [(s, p, f"templates.{i}.resources") for s, p in
                         fr.source_refs(t.get("resources", {}).get("add") or [])]
        old = {f["id"]: f for f in stored["forces"]}
        # Repository selections outlive the catalog entry. Never let another force inherit a
        # provisioned team's identity, including after the owner replaces its provisioning receipt.
        row = db.execute('SELECT body FROM force_catalog WHERE project_id=?', (project,)).fetchone()
        metadata = json.loads(row[0]) if row and row[0] else {}
        reserved = {json.loads(r[0])['team_id'] for r in db.execute(
            'SELECT response FROM request_receipt WHERE scope=?', ('engineering-provision:' + project,))}
        reserved.update(metadata.get('issuedTeams', []))
        reserved.update(metadata.get('retiredTeams', []))
        if any(f['id'] in reserved and f['id'] not in old for f in forces):
            raise conflict('This team ID was retired. Choose a new ID.', 'retired_team')
        if issued:
            reserved.add(issued)
        after = {t["id"]: t for t in templates}
        for i, f in enumerate(forces):
            got = _worker_refs(lib, after, f, f"forces.{i}")
            if {**f, "version": 0} != {**old.get(f["id"], {}), "version": 0}:
                refs += got
            _check_targets(db, lib, after, f, f"forces.{i}")
            known = {(p["id"], canonical(t)) for p in old.get(f["id"], {}).get("pools", [])
                     for t in p.get("targets", [])}
            for j, p in enumerate(f["pools"]):
                for k, t in enumerate(p.get("targets", [])):
                    if (p["id"], canonical(t)) in known:  # an unchanged target is resolved again at launch
                        continue
                    if actor != service.OWNER:
                        raise forbidden("only the owner sets a pool's target repositories")
                    _commit(t, f"forces.{i}.pools.{j}.targets.{k}")
        _check_sources(refs, source_bodies)

        def content(f, lib, by_role):  # a force with the templates it uses and their roles' resources: what a launch pins
            used = {tid: lib.get(tid) for tid in _used(f)}
            return ({**f, "version": 0}, used,
                    {t["role"]: by_role.get(t["role"]) for t in used.values() if t is not None})

        for f in forces:
            prev = old.get(f["id"])
            if prev is None:
                f["version"] = 1
            elif content(prev, before, stored["roleResources"]) == content(f, after, role_res):
                f["version"] = prev["version"]
            else:
                f["version"] = prev["version"] + 1
        db.execute("INSERT INTO force_catalog(project_id,generation,body) VALUES(?,?,?) ON CONFLICT(project_id) "
                   "DO UPDATE SET generation=excluded.generation, body=excluded.body",
                   (project, generation + 1, canonical({"templates": templates, "forces": forces,
                                                        "roleResources": role_res, "issuedTeams": sorted(reserved)})))
        return catalog(db, actor, project)

    return service.receipt(db, actor, f"force-catalog:{project}", body.get("requestId"), service.strip_key(body), make)


def snapshot(db, actor: str, project: str, force_id: Any, generation: Any) -> dict[str, Any]:
    """An independent copy of force `force_id` and the templates it uses, as library `generation` holds them, each
    pin checked again now; a mission runs on it whatever the library becomes."""
    service.require_cap(db, actor, project, "run")
    current, stored = _stored(db, project)
    if type(generation) is not int:
        raise bad("generation is the generation of the library read", location="generation")
    if generation != current:
        raise conflict("The task forces were changed elsewhere. Reload them before launching.", "stale_generation",
                       generation=current)
    force = next((f for f in stored["forces"] if f["id"] == force_id), None)
    if force is None:
        raise missing("task force not found")
    by_id = {t["id"]: t for t in stored["templates"]}
    roles, workflows, titles = _choices(db, actor, project)
    role_ids, wf_ids = {r["revision"] for r in roles}, {w["revision"] for w in workflows}
    templates = []
    fallback = {p.get("overrides", {}).get(str(n), p["template"])
                for p in force["pools"] if not p.get("targets") for n in range(1, p["max"] + 1)}
    for tid in _used(force):
        t = by_id.get(tid)
        if t is None:
            raise rejected(f"{force['name']} uses a template that is no longer in the library", "unknown_template")
        _check_pins(db, t, f"templates.{tid}", role_ids, wf_ids, check_repo=tid in fallback)
        templates.append(t)
    role_res = {t["role"]: stored["roleResources"][t["role"]] for t in templates if t["role"] in stored["roleResources"]}
    lib, used = {"roleResources": role_res}, {t["id"]: t for t in templates}
    refs = _worker_refs(lib, used, force, "force", launching=True)
    if refs:
        _check_sources(refs, _sources(db, actor, project)[1])
    _check_targets(db, lib, used, force, "force")
    for i, p in enumerate(force["pools"]):
        for k, t in enumerate(p.get("targets", [])):
            t["repo"], t["commit"] = _commit(t, f"force.pools.{i}.targets.{k}")
    return copy.deepcopy({"force": force, "templates": templates, "roleResources": role_res,
                          "roleNames": {t["role"]: titles[t["role"]] for t in templates}})
