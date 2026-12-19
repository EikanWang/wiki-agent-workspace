"""Agent Studio authoring: principals, projects, drafts, immutable revisions with their pins, the installed capability
descriptors and frozen run inputs.

Every write authenticates the actor, checks a project capability, resolves an actor-scoped request key against a
canonical digest (`receipt`) and commits its state and receipt in one store transaction. Validation does not have a
grammar of its own: a component is realised as a WAW native release (`release.py`) and checked by the native grammar
(`workflows/native/grammar.py`), the native type checker (`workflows/native/types.py`) and the Skill package
diagnostics (`skill_packages.py`).
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import re
import secrets
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import yaml

from .. import skill_packages as sp
from ..errors import ApiError
from ..workflows.native import grammar
from ..workflows.native.types import BUILTIN, check as check_value
from . import impls, modelspec, release
from . import sources as folders
from .release import canonical, digest_of
from .store import ROOT, atomic, connection, packages_root

KINDS = ("workflow", "agent", "skill", "type", "model", "tool", "policy", "role", "source", "agentsmd")
CAPS = ("read", "edit", "run", "debug", "approve", "answer", "admin")
REVIEWER_CAPS = ("read", "approve", "answer", "review")
VIEW_CAPS = ("review",)  # read restricted values (`access.viewer`); granted separately from CAPS
HOST_GRANTS = {"read", "write", "approve", "local_write", "sink_write", "answer"}
FORBIDDEN_GRANTS = {"network", "external_write", "credentials", "gpu"}
OWNER, REVIEWER = "local-owner", "local-reviewer"
NAME = re.compile(r"[A-Za-z][A-Za-z0-9 _.-]{0,79}")
REQUEST_KEY = re.compile(r"[A-Za-z0-9_.:-]{1,80}")
DEFAULT_BUDGET = 100
MAX_BUDGET = 512
DEFAULT_RETRIES, MAX_RETRIES = 2, 5  # transient retries of one activation (each makes at most retries + 1 attempts)
RUN_INPUT_LIMIT = 256 * 1024
DRAFT_LIMIT = 2_000_000
CATALOG_DIR = ROOT / "catalog"


# ====================================================================== small helpers
def new_id() -> str:
    return secrets.token_hex(10)


def now() -> float:
    return time.time()


def loads(text: Any) -> Any:
    return json.loads(text) if text is not None else None


def tick(db) -> int:
    db.execute("INSERT INTO studio_clock(singleton,seq) VALUES(1,1) ON CONFLICT(singleton) DO UPDATE SET seq=seq+1")
    return db.execute("SELECT seq FROM studio_clock WHERE singleton=1").fetchone()[0]


def bad(message: str, code: str = "bad_request", location: str | None = None, **details: Any) -> ApiError:
    return ApiError(400, code, message, details, location=location)


def rejected(message: str, code: str = "invalid", diagnostics: list[dict[str, Any]] | None = None,
             location: str | None = None) -> ApiError:
    return ApiError(422, code, message, {"diagnostics": diagnostics or []}, location=location)


def forbidden(message: str, code: str = "access_denied") -> ApiError:
    return ApiError(403, code, message)


def missing(message: str, code: str = "not_found") -> ApiError:
    return ApiError(404, code, message)


def conflict(message: str, code: str = "conflict", **details: Any) -> ApiError:
    return ApiError(409, code, message, details)


def store_file(db) -> Path:
    return Path(db.execute("PRAGMA database_list").fetchone()[2])


def errors_of(diags: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [d for d in diags if d.get("severity", "error") == "error"]


# ====================================================================== principals and grants
def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def tokens_file(path: Path) -> Path:
    return Path(str(path) + ".principals.json")


def read_tokens(path: Path) -> dict[str, str]:
    try:
        got = json.loads(tokens_file(path).read_text())
    except (OSError, ValueError):
        return {}
    return got if isinstance(got, dict) else {}


def write_tokens(path: Path, tokens: dict[str, str]) -> None:
    """The principals' token file, created 0600 (never readable by others, not even briefly) and swapped in whole."""
    f = tokens_file(path)
    tmp = f.with_name(f".{f.name}.{secrets.token_hex(6)}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w") as out:
            fd = -1
            out.write(json.dumps(tokens, indent=1))
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, f)
    except BaseException:
        if fd >= 0:
            os.close(fd)
        tmp.unlink(missing_ok=True)
        raise


def seed_principals(db, kept: dict[str, str]) -> dict[str, str] | None:
    """Two scoped synthetic principals with distinct project capabilities. Returns the tokens the caller writes to
    the 0600 token file (`write_tokens`) after this transaction commits, or None when the file it read (`kept`)
    still holds every principal's token. Principals whose file was lost (a crash between the commit and the write)
    get new tokens: only digests are stored, so a lost token cannot be recovered."""
    rows = {r[0]: r[1] for r in db.execute("SELECT principal_id, token_digest FROM principal WHERE principal_id IN "
                                           "(?,?)", (OWNER, REVIEWER))}
    if rows:
        if all(isinstance(kept.get(pid), str) and token_digest(kept[pid]) == dg for pid, dg in rows.items()):
            return None
        tokens = {pid: secrets.token_urlsafe(24) for pid in sorted(rows)}
        for pid, tok in tokens.items():
            db.execute("UPDATE principal SET token_digest=? WHERE principal_id=?", (token_digest(tok), pid))
        return tokens
    seq = tick(db)
    tokens = {}
    for pid, display, have in ((OWNER, "Local owner", CAPS), (REVIEWER, "Local reviewer", REVIEWER_CAPS)):
        tok = secrets.token_urlsafe(24)
        tokens[pid] = tok
        db.execute("INSERT INTO principal(principal_id,display,kind,token_digest,roles) VALUES(?,?,?,?,?)",
                   (pid, display, "synthetic", token_digest(tok), canonical(sorted(have))))
    db.execute("INSERT INTO project(project_id,name) SELECT 'local','Local host' WHERE NOT EXISTS "
               "(SELECT 1 FROM project WHERE project_id='local')")
    db.execute("INSERT INTO project_meta(project_id,created_by,origin,created_at,seq) VALUES('local',?,'system',?,?)",
               (OWNER, now(), seq))
    for pid, have in ((OWNER, CAPS), (REVIEWER, REVIEWER_CAPS)):
        for c in have:
            db.execute("INSERT INTO project_grant(principal_id,project_id,capability,granted_seq) VALUES(?,?,?,?)",
                       (pid, "local", c, seq))
    return tokens


def principal_for_token(db, token: str | None) -> str:
    """The principal a Studio token names; no token is the signed-in WAW user, who is the local owner."""
    if not token:
        return OWNER
    row = db.execute("SELECT principal_id FROM principal WHERE token_digest=?", (token_digest(token),)).fetchone()
    if row is None:
        raise ApiError(401, "unauthenticated", "unknown principal token")
    return row[0]


def caps(db, actor: str, project: str) -> set[str]:
    return {r[0] for r in db.execute("SELECT capability FROM project_grant WHERE principal_id=? AND project_id=? "
                                     "AND revoked=0", (actor, project))}


def require_cap(db, actor: str, project: Any, cap: str) -> None:
    have = caps(db, actor, project) if isinstance(project, str) else set()
    if not have - set(VIEW_CAPS):  # a view right alone (reading restricted values) shows no project
        raise missing("project not found")
    if cap not in have:
        raise forbidden(f"{cap} is not granted on this project")


def receipt(db, actor: str, scope: str, key: Any, body: Any, fn):
    """Actor-scoped idempotency: an identical replay returns the original response, another body under the same key
    is a conflict. (The HTTP Idempotency-Key middleware holds no in-flight lock, so the store enforces this.)"""
    if key is None:
        return fn()
    if not (isinstance(key, str) and REQUEST_KEY.fullmatch(key)):
        raise bad("requestId must be 1-80 safe characters", location="requestId")
    dg = digest_of(body)
    row = db.execute("SELECT digest,response FROM request_receipt WHERE actor=? AND scope=? AND request_key=?",
                     (actor, scope, key)).fetchone()
    if row:
        if row["digest"] != dg:
            raise conflict("requestId already used with another request", "request_conflict")
        return dict(json.loads(row["response"]), replayed=True)
    res = fn()
    db.execute("INSERT INTO request_receipt(actor,scope,request_key,digest,response,seq) VALUES(?,?,?,?,?,?)",
               (actor, scope, key, dg, canonical(res), tick(db)))
    return res


def strip_key(body: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in body.items() if k != "requestId"}


# ====================================================================== capability descriptors
def descriptor_problems(d: Any, types: dict[str, Any]) -> list[str]:
    """What is wrong with one typed capability descriptor (its implementation must be registered in `impls`)."""
    impls.load()
    if not isinstance(d, dict) or not isinstance(d.get("ref"), str) or not re.fullmatch(r"[a-z][a-z0-9.-]*@\d+", d["ref"]):
        return ["a descriptor has a ref <name>@<version>"]
    out: list[str] = []
    kind = d.get("kind")
    table = {"task": impls.IMPLS, "end": impls.IMPLS, "wait": impls.IMPLS, "provider": impls.PROVIDERS,
             "tool": impls.TOOLS}.get(kind)
    if table is None:
        return [f"{d['ref']}: kind is one of task, end, wait, provider, tool"]
    if d.get("impl") not in table:
        out.append(f"{d['ref']}: no registered implementation {d.get('impl')!r}")
    if d.get("effect") not in ("none", "read", "write"):
        out.append(f"{d['ref']}: effect is none, read or write")
    if "ports" in d and not (d["ports"] == "site" and kind in ("task", "end") and not d.get("inputs")
                             and not d.get("outputs")):
        out.append(f"{d['ref']}: ports is site (a task or End whose ports each node binds), with no fixed ports")
    if d.get("effect") == "write" and d.get("sink") != "isolated":
        out.append(f"{d['ref']}: a write capability writes only to the isolated sink")
    if kind in ("task", "end", "wait"):
        for side in ("inputs", "outputs"):
            for port, t in (d.get(side) or {}).items():
                name = t if isinstance(t, str) else (t or {}).get("type")
                if name not in types:
                    out.append(f"{d['ref']}.{side}.{port}: unknown type {name!r}")
        for oc, ports in (d.get("outcomes") or {}).items():
            if not set(ports) <= set(d.get("outputs") or {}):
                out.append(f"{d['ref']}.outcomes.{oc}: names a port that is not an output")
        if kind == "end" and not set(d.get("statuses") or ()) <= set(BUILTIN["RunStatus"]["values"]):
            out.append(f"{d['ref']}.statuses: run statuses only")
        if kind == "wait" and ((d.get("outcomes") or {}).get("timeout") != [] or not d.get("event")):
            out.append(f"{d['ref']}: a wait names its event and has an empty timeout outcome")
        if kind == "wait" and (d.get("reply") not in types or d.get("grant") not in ("answer", "approve")):
            out.append(f"{d['ref']}: a wait names the type of its reply and the grant (answer or approve) a reply needs")
        if kind == "wait" and d.get("decisions") is not None and not (
                isinstance(d["decisions"], dict) and set(d["decisions"].values()) <= set(d.get("outcomes") or {}) - {"timeout"}):
            out.append(f"{d['ref']}.decisions: maps reply values to non-timeout outcomes")
        if kind == "wait" and d.get("deadlineBy") is not None and not (
                isinstance(d["deadlineBy"], str) and ((d.get("inputs") or {}).get(d["deadlineBy"]) == "Number" or (
                    "." in d["deadlineBy"] and d["deadlineBy"].partition(".")[0] in (d.get("inputs") or {})))):
            out.append(f"{d['ref']}.deadlineBy: names a Number input, or a field of a record input (port.field), "
                       "carrying the absolute deadline")
    if kind == "provider":
        out += modelspec.descriptor_problems(d)
        if d.get("usageScope", "request") not in ("request", "host"):
            out.append(f"{d['ref']}.usageScope: request (each call's usage is reported) or host (opaque)")
        for k, t in (d.get("settings") or {}).items():
            if t not in types:
                out.append(f"{d['ref']}.settings.{k}: unknown type {t!r}")
    return out


def install_catalog(db, packs=("core",)) -> list[str]:
    """Install capability packs: their named types and typed descriptors. An installed interface never changes (a
    trigger refuses it); a new interface is a new ref."""
    seq = tick(db)
    out = []
    for pack in packs:
        added = False
        raw = (CATALOG_DIR / f"{pack}.json").read_bytes()
        data = json.loads(raw)
        types = {**BUILTIN, **release.core_types(db)}
        for name, t in data.get("types", {}).items():
            if not release.TYPE_NAME.fullmatch(name) or name in BUILTIN:
                raise ValueError(f"{pack}: {name} is not a type name a pack may define")
            probs = release.type_problems(t, {**types, **data["types"]}, f"{pack}.types.{name}")
            if probs:
                raise ValueError(probs[0]["path"] + ": " + probs[0]["message"])
        types.update(data.get("types", {}))
        for name, t in sorted(data.get("types", {}).items()):
            desc = {"ref": name, "kind": "type", "label": name, "type": t}
            added |= _install(db, pack, desc, seq)
            out.append(name)
        for d in sorted(data.get("descriptors", []), key=lambda d: d["ref"]):
            probs = descriptor_problems(d, types)
            if probs:
                raise ValueError("; ".join(probs))
            added |= _install(db, pack, d, seq)
            out.append(d["ref"])
        # a later build may add descriptors to an installed pack: the pack row then records the bytes it installed
        db.execute("INSERT INTO domain_pack(pack,catalog_digest,installed_seq) VALUES(?,?,?) ON CONFLICT(pack) DO "
                   + ("UPDATE SET catalog_digest=excluded.catalog_digest" if added else "NOTHING"),
                   (pack, hashlib.sha256(raw).hexdigest(), seq))
    return out


def missing_descriptors(db, pack: str = "core") -> list[str]:
    """The descriptors of a pack of this build that the store has not installed yet."""
    have = {r[0] for r in db.execute("SELECT ref FROM capability")}
    data = json.loads((CATALOG_DIR / f"{pack}.json").read_bytes())
    return sorted(set(data.get("types", {})) - have | {d["ref"] for d in data.get("descriptors", [])} - have)


class InterfaceChanged(ValueError):
    """A descriptor of this build whose installed interface (same ref) is another."""


WORDING = ("label", "description")  # what a later build may reword without a new version: not the interface


def interface_of(d: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in d.items() if k not in WORDING}


def _install(db, pack: str, d: dict[str, Any], seq: int) -> bool:
    """Install one descriptor. An installed one is kept as the store installed it (its releases pin those bytes):
    a later build that only rewords it changes nothing, one that changes its interface is refused."""
    dg = digest_of(d)
    row = db.execute("SELECT digest, descriptor FROM capability WHERE ref=?", (d["ref"],)).fetchone()
    if row is not None:
        if row[0] != dg and interface_of(json.loads(row[1])) != interface_of(d):
            raise InterfaceChanged(f"{d['ref']} is installed with another interface (a change is a new version)")
        return False
    db.execute("INSERT INTO capability(ref,pack,kind,descriptor,digest,impl,installed_seq) VALUES(?,?,?,?,?,?,?)",
               (d["ref"], pack, d["kind"], canonical(d), dg, d.get("impl"), seq))
    return True


def catalog_digest(db) -> str:
    return digest_of([[r[0], r[1]] for r in db.execute("SELECT ref, digest FROM capability ORDER BY ref")])


def capabilities(db, actor: str, kind: str | None = None) -> list[dict[str, Any]]:
    require_cap(db, actor, "local", "read")
    out = []
    for r in db.execute("SELECT ref, pack, kind, descriptor, digest FROM capability ORDER BY kind, ref"):
        if kind and r["kind"] != kind:
            continue
        d = json.loads(r["descriptor"])
        out.append({"ref": r["ref"], "pack": r["pack"], "kind": r["kind"], "digest": r["digest"], "descriptor": d,
                    **({"declared": modelspec.declared(d), "options": modelspec.options()}
                       if r["kind"] == "provider" else {})})
    return out


# ====================================================================== projects
def create_project(db, actor: str, name: Any, key: Any = None, with_root: bool = False) -> dict[str, Any]:
    if not (isinstance(name, str) and NAME.fullmatch(name)):
        raise bad("project name must be 1-80 letters, digits, spaces or ._-", location="name")
    if "admin" not in caps(db, actor, "local"):
        raise forbidden("creating projects requires admin")
    if not isinstance(with_root, bool):
        raise bad("withRoot must be a boolean", location="withRoot")

    def make():
        pid = "p" + new_id()[:15]
        seq = tick(db)
        db.execute("INSERT INTO project(project_id,name) VALUES(?,?)", (pid, name))
        db.execute("INSERT INTO project_meta(project_id,created_by,origin,created_at,seq) VALUES(?,?,?,?,?)",
                   (pid, actor, "blank", now(), seq))
        for c in CAPS:
            db.execute("INSERT INTO project_grant(principal_id,project_id,capability,granted_seq) VALUES(?,?,?,?)",
                       (actor, pid, c, seq))
        if actor != REVIEWER:
            for c in REVIEWER_CAPS:
                db.execute("INSERT INTO project_grant(principal_id,project_id,capability,granted_seq) VALUES(?,?,?,?)",
                           (REVIEWER, pid, c, seq))
        result = {"project": pid, "name": name, "origin": "blank"}
        if with_root:
            # One transaction and receipt for both objects. Run inputs live in the initially empty data map.
            graph = empty_body("workflow")
            graph["nodes"]["End"] = {"kind": "end", "in": {}, "out": {}}
            graph["returns"] = []
            root = create_draft(db, actor, {"project": pid, "kind": "workflow", "name": name, "body": graph})
            result["root"] = root["definition"]
        return result
    payload = {"name": name, "withRoot": True} if with_root else {"name": name}
    return receipt(db, actor, "project", key, payload, make)


def list_projects(db, actor: str) -> list[dict[str, Any]]:
    rows = db.execute("SELECT p.project_id, p.name, m.origin FROM project p JOIN project_meta m USING(project_id) "
                      "WHERE m.origin!='system' AND p.project_id IN (SELECT project_id FROM project_grant "
                      "WHERE principal_id=? AND capability='read' AND revoked=0) ORDER BY m.seq", (actor,)).fetchall()
    return [{"project": r[0], "name": r[1], "origin": r[2], "capabilities": sorted(caps(db, actor, r[0]))} for r in rows]


def project_busy(db, project: str) -> str | None:
    """What still runs in `project` and keeps it from being removed: "runs", "missions", "copilot" or None."""
    from .runs import TERMINAL

    states = db.execute("SELECT r.status FROM run_meta m LEFT JOIN wf_runs r ON r.id=m.run_id WHERE m.project_id=?",
                        (project,))
    if any(row[0] not in TERMINAL for row in states):
        return "runs"
    if db.execute("SELECT 1 FROM force_mission WHERE project_id=? AND status NOT IN "
                  "('completed','cancelled','failed') LIMIT 1", (project,)).fetchone():
        return "missions"
    from . import discussion
    if discussion.answering(db, project):
        return "copilot"
    return None


def workspace_busy(db) -> str | None:
    """`project_busy` for every project of the store, including removed and system ones that still hold records."""
    ids = {r[0] for q in ("SELECT project_id FROM project_meta", "SELECT DISTINCT project_id FROM run_meta",
                          "SELECT DISTINCT project_id FROM force_mission",
                          "SELECT DISTINCT project_id FROM copilot_thread") for r in db.execute(q)}
    for project in sorted(i for i in ids if i is not None):
        if why := project_busy(db, project):
            return why
    return None


def remove_project(db, actor: str, project: str) -> dict[str, str]:
    """Retire the directory entry and all access together. Frozen history stays in the store ledger."""
    require_cap(db, actor, project, "admin")
    if not db.execute("SELECT 1 FROM project_meta WHERE project_id=? AND origin!='system'", (project,)).fetchone():
        raise missing("project not found")
    why = project_busy(db, project)
    if why == "runs":
        raise conflict("Finish or stop the project's runs before removing it.", "project_busy")
    if why == "missions":
        raise conflict("Finish or cancel the project's missions before removing it.", "project_busy")
    if why == "copilot":
        raise conflict("Wait for Copilot to finish before removing this project.", "project_busy")
    from . import force_ideas
    force_ideas.remove_project(db, project)
    db.execute("UPDATE project_grant SET revoked=1 WHERE project_id=?", (project,))
    db.execute("DELETE FROM project_meta WHERE project_id=?", (project,))
    return {"removed": project}


def set_grant(db, actor: str, project: str, principal: str, capability: str, granted: bool) -> dict[str, Any]:
    require_cap(db, actor, project, "admin")
    if principal == "local-host":
        from . import access
        return access.set_host_grant(db, actor, project, capability, granted)
    if capability not in CAPS + VIEW_CAPS:
        raise bad("unknown capability", location="capability")
    if not db.execute("SELECT 1 FROM principal WHERE principal_id=?", (principal,)).fetchone():
        raise missing("no such principal")
    db.execute("INSERT INTO project_grant(principal_id,project_id,capability,granted_seq,revoked) VALUES(?,?,?,?,?) "
               "ON CONFLICT(principal_id,project_id,capability) DO UPDATE SET revoked=excluded.revoked, "
               "granted_seq=excluded.granted_seq", (principal, project, capability, tick(db), 0 if granted else 1))
    return {"principal": principal, "capability": capability, "granted": bool(granted)}


# ====================================================================== blobs and Skill packages
def put_blob(db, data: bytes) -> str:
    dg = hashlib.sha256(data).hexdigest()
    db.execute("INSERT OR IGNORE INTO blob(digest,size,bytes) VALUES(?,?,?)", (dg, len(data), data))
    return dg


def get_blob(db, dg: str) -> bytes:
    row = db.execute("SELECT bytes FROM blob WHERE digest=?", (dg,)).fetchone()
    if row is None:
        raise missing("blob not found")
    return bytes(row[0])


def reader(db):
    return lambda dg: get_blob(db, dg)


def _file_bytes(path: str, f: Any) -> tuple[bytes, bool]:
    if not isinstance(f, dict):
        raise bad(f"file {path} must be an object", location=f"files.{path}")
    if isinstance(f.get("base64"), str):
        try:
            return base64.b64decode(f["base64"], validate=True), bool(f.get("executable"))
        except (binascii.Error, ValueError):
            raise bad(f"file {path} has invalid base64", location=f"files.{path}.base64") from None
    if isinstance(f.get("text"), str):
        return f["text"].encode("utf-8"), bool(f.get("executable"))
    raise bad(f"file {path} needs text or base64", location=f"files.{path}")


def skill_tree(db, body: Any, origin: dict[str, Any] | None = None) -> dict[str, Any]:
    """A Skill body as a package tree ({root, entries}), its bytes in the store's blobs. Accepted forms: a tree
    ({root, entries} of stored blobs), a complete file set ({root, files: {path: {text | base64, executable}}}) or
    the editor's operations on the current tree ({ops: [...]}, `skill_packages.apply_ops`)."""
    tree, blobs = build_skill_tree(db, body, origin)
    for data in blobs.values():
        put_blob(db, data)
    return tree


def build_skill_tree(db, body: Any, origin: dict[str, Any] | None = None) -> tuple[dict[str, Any], dict[str, bytes]]:
    """`skill_tree` without storing anything: the tree and the new bytes it names (digest → bytes)."""
    try:
        if isinstance(body, dict) and "ops" in body:
            base = origin or {"root": body.get("root") or "skill", "entries": {}}
            tree, blobs = sp.apply_ops(base, body["ops"], reader(db), base, reader(db))
        elif isinstance(body, dict) and "files" in body:
            files = body.get("files") or {}
            if not isinstance(files, dict):
                raise bad("files maps paths to files", location="files")
            tree, blobs = sp.build_tree(body.get("root") or "skill",
                                        [(p, *_file_bytes(p, f)) for p, f in sorted(files.items())])
        elif isinstance(body, dict) and isinstance(body.get("entries"), dict):
            for p, e in body["entries"].items():
                if not db.execute("SELECT 1 FROM blob WHERE digest=? AND size=?", (e.get("sha256"), e.get("bytes"))).fetchone():
                    raise bad(f"{p} names content this store does not have", location=f"entries.{p}")
            sp.safe_component(body.get("root"), "the package root")
            sp.check_paths(body["entries"])
            tree, blobs = {"root": body["root"], "entries": {p: {"sha256": e["sha256"], "bytes": e["bytes"],
                                                                 "executable": bool(e.get("executable"))}
                                                             for p, e in body["entries"].items()}}, {}
        else:
            raise bad("a Skill body is {root, files} or {ops}", location="body")
    except sp.PackageProblem as exc:
        raise ApiError(exc.status if exc.status != 400 else 422, exc.code, str(exc), exc.details,
                       location=exc.details.get("path")) from None
    return tree, blobs


def skill_meta(db, tree: dict[str, Any]) -> dict[str, Any]:
    """The YAML front matter of a Skill's SKILL.md (empty if it has none or it is not valid)."""
    e = tree.get("entries", {}).get(sp.ENTRY)
    if e is None:
        return {}
    data = get_blob(db, e["sha256"])
    if not sp.is_text(data):
        return {}
    return meta_of_text(data.decode("utf-8"))


def meta_of_text(text: str) -> dict[str, Any]:
    fm = sp.split_frontmatter(text)[0]
    try:
        meta = yaml.load(fm, Loader=sp._Yaml) if fm is not None else None  # noqa: S506 (a SafeLoader subclass)
    except yaml.YAMLError:
        return {}
    return meta if isinstance(meta, dict) else {}


# ====================================================================== definitions and drafts
def definition(db, def_id: str):
    row = db.execute("SELECT * FROM definition WHERE def_id=?", (def_id,)).fetchone()
    if row is None:
        raise missing("definition not found")
    return row


def draft_row(db, actor: str, draft_id: str, cap: str = "read"):
    row = db.execute("SELECT * FROM draft WHERE draft_id=?", (draft_id,)).fetchone()
    if row is None:
        raise missing("draft not found")
    require_cap(db, actor, row["project_id"], cap)
    from . import access
    if (row["private"] and row["owner"] != actor) or row["def_id"] in access.hidden(db, actor, row["project_id"]):
        raise missing("draft not found")
    return row


def draft_view(db, row) -> dict[str, Any]:
    d = definition(db, row["def_id"])
    return {"draft": row["draft_id"], "definition": row["def_id"], "project": row["project_id"], "kind": d["kind"],
            "name": d["name"], "generation": row["generation"], "baseRevision": row["base_rev"],
            "body": loads(row["body"]), "layout": loads(row["layout"]), "private": bool(row["private"]),
            "owner": row["owner"], "discarded": bool(row["discarded"])}


def empty_body(kind: str) -> dict[str, Any]:
    return {"workflow": {"schemaVersion": 4, "registry": "studio@1", "entry": "", "returns": ["completed"],
                         "data": {}, "nodes": {}},
            "agent": {"interface": {"inputs": {}, "outputs": {}, "outcomes": {}}, "instructions": "",
                      "model": None, "skill": None, "tools": [], "policy": None},
            "skill": {"root": "skill", "entries": {}},
            "type": {"type": {"kind": "record", "fields": []}},
            "model": {"provider": None, "settings": {}},
            "tool": {"capability": None, "scope": "read"},
            "policy": {"allow": ["read"], "budget": DEFAULT_BUDGET},
            "role": {"title": "", "tools": []},
            "source": folders.empty(),
            "agentsmd": {"text": "", "scope": "agent"}}[kind]


def _normalise(db, kind: str, content: Any, base: dict[str, Any] | None = None) -> dict[str, Any]:
    if not isinstance(content, dict):
        raise bad("body must be an object", location="body")
    if kind == "skill":
        content = skill_tree(db, content, base)
    if len(canonical(content)) > DRAFT_LIMIT:
        raise bad("draft too large", location="body")
    return content


def create_draft(db, actor: str, body: dict[str, Any]) -> dict[str, Any]:
    project = body.get("project")
    require_cap(db, actor, project, "edit")

    def make():
        seq = tick(db)
        if body.get("fromRevision"):
            rev = revision_row(db, actor, body["fromRevision"])
            if rev["project_id"] != project:
                raise rejected("the revision belongs to another project", "cross_project", location="fromRevision")
            def_id, kind = rev["def_id"], rev["kind"]
            content, layout, base = loads(rev["body"]), loads(rev["layout"]), rev["rev_id"]
        elif body.get("definition"):
            d = definition(db, body["definition"])
            if d["project_id"] != project:
                raise rejected("the definition belongs to another project", "cross_project", location="definition")
            def_id, kind, base = d["def_id"], d["kind"], None
            if body.get("baseRevision") is not None:  # the revision the editor's working copy started from
                b = release._rev(db, body["baseRevision"]) if isinstance(body["baseRevision"], str) else None
                if b is None or b["def_id"] != def_id:
                    raise bad("baseRevision is a revision of this definition", location="baseRevision")
                base = b["rev_id"]
            content, layout = body.get("body") or empty_body(kind), body.get("layout") or {}
        else:
            kind, name = body.get("kind"), body.get("name")
            if kind not in KINDS:
                raise bad("kind must be one of " + ", ".join(KINDS), location="kind")
            if not (isinstance(name, str) and NAME.fullmatch(name)):
                raise bad("name must be 1-80 letters, digits, spaces or ._-", location="name")
            if kind == "type" and not (release.TYPE_NAME.fullmatch(name) and name not in release.known_types(db)):
                raise bad("a type name is a capitalised identifier that is not a catalog type", location="name")
            if db.execute("SELECT 1 FROM definition WHERE project_id=? AND kind=? AND name=?",
                          (project, kind, name)).fetchone():
                raise conflict(f"a {kind} named {name} exists", "name_taken")
            def_id = kind[:2] + "_" + new_id()[:14]
            db.execute("INSERT INTO definition(def_id,project_id,kind,name,created_by,created_seq) VALUES(?,?,?,?,?,?)",
                       (def_id, project, kind, name, actor, seq))
            content, layout, base = body.get("body") or empty_body(kind), body.get("layout") or {}, None
        content = _normalise(db, kind, content)
        if not isinstance(layout, dict):
            raise bad("layout must be an object", location="layout")
        did = "dr_" + new_id()[:16]
        db.execute("INSERT INTO draft(draft_id,def_id,project_id,owner,private,generation,base_rev,body,layout,updated_seq) "
                   "VALUES(?,?,?,?,?,?,?,?,?,?)", (did, def_id, project, actor, 1 if body.get("private") else 0, 1, base,
                                                   canonical(content), canonical(layout), seq))
        return draft_view(db, db.execute("SELECT * FROM draft WHERE draft_id=?", (did,)).fetchone())
    return receipt(db, actor, "draft.create", body.get("requestId"), strip_key(body), make)


def update_draft(db, actor: str, draft_id: str, body: dict[str, Any]) -> dict[str, Any]:
    """Save a draft. `generation` is the generation the editor last read: a save from an older one is stale."""
    row = draft_row(db, actor, draft_id, "edit")
    if row["discarded"]:
        raise conflict("the draft was discarded", "draft_discarded")
    if body.get("generation") != row["generation"]:
        raise conflict(f"draft generation is {row['generation']}, not {body.get('generation')}", "stale_generation",
                       generation=row["generation"])
    kind = definition(db, row["def_id"])["kind"]
    content = loads(row["body"])
    if "body" in body:
        content = _normalise(db, kind, body["body"], loads(row["body"]) if kind == "skill" else None)
    layout = body.get("layout", loads(row["layout"]))
    if not isinstance(layout, dict):
        raise bad("layout must be an object", location="layout")
    db.execute("UPDATE draft SET body=?, layout=?, generation=generation+1, updated_seq=? WHERE draft_id=?",
               (canonical(content), canonical(layout), tick(db), draft_id))
    return draft_view(db, db.execute("SELECT * FROM draft WHERE draft_id=?", (draft_id,)).fetchone())


def discard_draft(db, actor: str, draft_id: str) -> dict[str, Any]:
    draft_row(db, actor, draft_id, "edit")
    db.execute("UPDATE draft SET discarded=1, updated_seq=? WHERE draft_id=?", (tick(db), draft_id))
    return {"draft": draft_id, "discarded": True}


def get_draft(db, actor: str, draft_id: str) -> dict[str, Any]:
    return draft_view(db, draft_row(db, actor, draft_id))


def list_drafts(db, actor: str, project: str) -> list[dict[str, Any]]:
    require_cap(db, actor, project, "read")
    rows = db.execute("SELECT * FROM draft WHERE project_id=? AND discarded=0 AND (private=0 OR owner=?) "
                      "ORDER BY updated_seq DESC", (project, actor)).fetchall()
    from . import access
    gone = access.hidden(db, actor, project)
    return [{k: v for k, v in draft_view(db, r).items() if k not in ("body", "layout")} for r in rows
            if r["def_id"] not in gone]


# ====================================================================== pins
def _project_rev(db, project: str, rev_id: Any, kind: str):
    if not isinstance(rev_id, str):
        return None
    row = release._rev(db, rev_id)
    return row if row is not None and row["project_id"] == project and row["kind"] == kind else None


def latest_type(db, project: str, name: str) -> str | None:
    row = db.execute("SELECT r.rev_id FROM revision r JOIN definition d USING(def_id) WHERE d.project_id=? AND "
                     "d.kind='type' AND d.name=? ORDER BY r.number DESC LIMIT 1", (project, name)).fetchone()
    return row[0] if row else None


def project_agentsmd(db, project: str) -> list[tuple[str, str]]:
    """The project-wide AGENTS.md files an Agent that inherits them is given, in name order: (definition, latest
    revision) of every AGENTS.md that is not archived and whose latest revision has scope "project"."""
    out = []
    for d in db.execute("SELECT def_id FROM definition WHERE project_id=? AND kind='agentsmd' AND archived=0 "
                        "ORDER BY name, def_id", (project,)).fetchall():
        r = db.execute("SELECT rev_id, body FROM revision WHERE def_id=? ORDER BY number DESC LIMIT 1",
                       (d[0],)).fetchone()
        if r is not None and (loads(r[1]) or {}).get("scope") == "project":
            out.append((d[0], r[0]))
    return out


def inherited_agentsmd(db, project: str, body: dict[str, Any]) -> list[str]:
    """The project-wide AGENTS.md revisions an Agent body that inherits them is given now (those it also picks itself
    are given once, where it picks them)."""
    am = body.get("agentsMd") if isinstance(body.get("agentsMd"), dict) else {}
    files = am["files"] if isinstance(am.get("files"), list) else []
    own = {r["def_id"] for t in files if (r := _project_rev(db, project, t, "agentsmd")) is not None}
    return [r for d, r in project_agentsmd(db, project) if d not in own]


def with_inherited(db, project: str, kind: str, body: dict[str, Any]) -> dict[str, Any]:
    """An Agent body as it is frozen: `agentsMd.inherited` lists the project-wide AGENTS.md revisions of now when it
    inherits them (pinned at freeze, as a type is), and is absent otherwise. Other bodies are returned as they are."""
    am = body.get("agentsMd") if kind == "agent" else None
    if not isinstance(am, dict):
        return body
    am = {k: v for k, v in am.items() if k != "inherited"}
    if am.get("inherit"):
        am["inherited"] = inherited_agentsmd(db, project, body)
    return {**body, "agentsMd": am}


def agentsmd_problems(db, project: str, body: dict[str, Any]) -> list[dict[str, Any]]:
    """The problems of an Agent body's AGENTS.md choice as it would be frozen: its shape, a pin that is missing (a
    picked or inherited revision gone or not of this project) and the limits of every file it is given together."""
    if body.get("agentsMd") is None:
        return []
    from . import agentsmd
    ps, probs = pins(db, project, "agent", body)
    return (agentsmd.choice_problems(body["agentsMd"]) + [p for p in probs if p["path"].startswith("agentsMd")]
            + agentsmd.total_problems(agentsmd.files_of(db, ps)))


def pins(db, project: str, kind: str, body: dict[str, Any]) -> tuple[list[tuple[str, str]], list[dict[str, Any]]]:
    """The exact revisions a component body pins (site, revision) and the problems of its references. A type is
    referenced by name and pinned at the project's latest revision of that name when the component is saved."""
    out: list[tuple[str, str]] = []
    probs: list[dict[str, Any]] = []
    core = release.known_types(db)
    names: set[str] = set()

    def need(site: str, rid: Any, k: str) -> None:
        row = _project_rev(db, project, rid, k)
        if row is None:
            probs.append({"path": site, "code": "missing_pin", "message": f"select an exact {k} revision of this project",
                          "severity": "error"})
        else:
            out.append((site, row["rev_id"]))

    if kind == "workflow":
        names |= release.data_types(body)
        for path, n in release.handler_refs(body):
            if n.get("kind") == "agent":
                h = n.get("handler")
                need(f"nodes.{path}.handler", h[6:] if isinstance(h, str) and h.startswith("agent.") else None, "agent")
            elif n.get("kind") == "workflowAgent":
                ref = n.get("workflow") if isinstance(n.get("workflow"), dict) else {}
                row = db.execute("SELECT r.rev_id FROM revision r JOIN definition d USING(def_id) WHERE d.def_id=? AND "
                                 "d.project_id=? AND d.kind='workflow' AND r.number=?",
                                 (ref.get("id"), project, ref.get("revision"))).fetchone()
                if row is None:
                    probs.append({"path": f"nodes.{path}.workflow", "code": "missing_pin", "severity": "error",
                                  "message": "select an exact workflow revision of this project ({id, revision})"})
                else:
                    out.append((f"nodes.{path}.workflow", row[0]))
    elif kind == "agent":
        iface = body.get("interface") or {}
        names |= release.interface_types(iface)
        need("model", body.get("model"), "model")
        need("skill", body.get("skill"), "skill")
        for i, t in enumerate(body.get("tools") or []):
            need(f"tools[{i}]", t, "tool")
        if body.get("policy") is not None:
            need("policy", body.get("policy"), "policy")
        if body.get("role") is not None:
            need("role", body.get("role"), "role")
        for i, t in enumerate(body["sources"] if isinstance(body.get("sources"), list) else []):
            need(f"sources[{i}]", t, "source")
        am = body.get("agentsMd")
        if isinstance(am, dict):
            files = am["files"] if isinstance(am.get("files"), list) else []
            for i, t in enumerate(files):
                need(f"agentsMd.files[{i}]", t, "agentsmd")
            if am.get("inherit"):
                got = am.get("inherited")
                for i, t in enumerate(got if isinstance(got, list) else inherited_agentsmd(db, project, body)):
                    need(f"agentsMd.inherited[{i}]", t, "agentsmd")
    elif kind == "tool":
        for i, t in enumerate(body["sources"] if isinstance(body.get("sources"), list) else []):
            need(f"sources[{i}]", t, "source")
    elif kind == "type":
        names |= release.type_refs(body.get("type"))
    elif kind == "role":
        for i, t in enumerate(body.get("tools") or []):
            need(f"tools[{i}]", t, "tool")
    elif kind == "policy" and isinstance(body.get("rules"), list):
        for i, r in enumerate(body["rules"]):
            for k in ("role", "tool"):
                if isinstance(r, dict) and r.get(k) is not None:
                    need(f"rules[{i}].{k}", r[k], k)
    for name in sorted(names - set(core)):
        rid = latest_type(db, project, name)
        if rid is not None:
            out.append((f"type:{name}", rid))
    return sorted(set(out)), probs


# ====================================================================== validation
def diag(path: str, code: str, message: str, repair: str | None = None) -> dict[str, Any]:
    return {"path": path, "code": code, "message": message, "severity": "error", **({"repair": repair} if repair else {})}


def model_problems(db, pd: dict[str, Any], body: dict[str, Any], types: dict[str, Any]) -> list[dict[str, Any]]:
    """Every field of a Model body its adapter does not allow, at that field: an undeclared or mistyped setting, a
    model identifier, modality, option or limit the adapter does not declare, a connection the host does not
    authorize, and a `capabilities` subset beyond what the Model offers."""
    out = _settings_problems(db, pd, body.get("settings") or {}, types) + modelspec.problems(pd, body, diag)
    if pd.get("impl") == "provider.hostCli" and isinstance(body.get("settings"), dict):
        out += _host_cli_problems(body["settings"])
    cs = body.get("capabilities")  # optional: the subset of the provider's capabilities this model offers
    have = modelspec.tags(modelspec.declared(pd))
    if cs is not None and not (isinstance(cs, list) and set(cs) <= set(have)):
        out.append(diag("capabilities", "invalid_capabilities", f"capabilities lists some of {', '.join(have) or '(none)'}"))
    return out


def model_tags(pd: dict[str, Any], body: dict[str, Any]) -> set[str]:
    """The capability tags a Model offers: what its pinned fields resolve to, narrowed by its `capabilities`."""
    have = set(modelspec.tags(modelspec.spec(pd, body)))
    return have & set(body["capabilities"]) if isinstance(body.get("capabilities"), list) else have


def _host_cli_problems(st: dict[str, Any]) -> list[dict[str, Any]]:
    """A live Model's settings against the host agent-CLI contract (`registry.MODEL_ADAPTERS["agent-cli"]`), its
    `model` with an optional `#level` (`hostcli.split_model`); whether this host calls it now (live models on, the
    provider enabled) is a warning here and checked again at launch."""
    from ..workflows.native.registry import MODEL_ADAPTERS
    from .impls import hostcli

    c = MODEL_ADAPTERS["agent-cli"]["settings"]
    out = []
    if st.get("provider") not in c["provider"]["of"]:
        out.append(diag("settings.provider", "invalid_setting", f"provider is one of {', '.join(c['provider']['of'])}",
                        "pick the agent CLI that answers"))
    m = st.get("model", "")
    base, level = hostcli.split_model(m) if isinstance(m, str) else ("", None)
    if not (isinstance(m, str) and len(base) <= c["model"]["maxLength"] and re.fullmatch(c["model"]["pattern"], base)):
        out.append(diag("settings.model", "invalid_setting",
                        f"{c['model']['patternDoc']}, optionally followed by # and a reasoning level (such as #high)"))
    elif level is not None and not hostcli.LEVEL.fullmatch(level):
        out.append(diag("settings.model", "invalid_setting", f"the reasoning level after # is {hostcli.LEVEL_DOC}"))
    for k in ("timeoutSeconds", "maxOutputChars"):
        v = st.get(k)
        top = min(c[k]["max"], 3500) if k == "timeoutSeconds" else c[k]["max"]  # within the descriptor's timeMs
        if v is not None and not (type(v) is int and c[k]["min"] <= v <= top):
            out.append(diag(f"settings.{k}", "invalid_setting", f"{k} is {c[k]['min']}..{top}"))
    if not out:
        out += [dict(p, severity="warning") for p in hostcli.problems(st, "")]
    return out


def _settings_problems(db, pd: dict[str, Any], settings: Any, types: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    if not isinstance(settings, dict):
        return [diag("settings", "invalid_settings", "settings is an object")]
    for k, v in settings.items():
        t = (pd.get("settings") or {}).get(k)
        if t is None:
            out.append(diag(f"settings.{k}", "unsupported_setting", f"{pd['ref']} has no setting {k}"))
        else:
            out += [dict(d, severity="error") for d in check_value(v, {"ref": t}, types, f"settings.{k}")]
    return out


MAX_TOOL_TIMEOUT_MS = 600_000


def tool_ports(td: dict[str, Any], body: dict[str, Any]) -> tuple[dict[str, Any], Any, str]:
    """The typed ports of a Tool: the operation's own (`inputs`, `result` of its descriptor) when it declares them,
    else the ones the Tool revision pins; and which of the two they come from."""
    if td.get("inputs") is not None or td.get("result") is not None:
        return dict(td.get("inputs") or {}), td.get("result"), "operation"
    return dict(body.get("inputs") or {}) if isinstance(body.get("inputs"), dict) else {}, body.get("result"), "tool"


def tool_args_problems(inputs: dict[str, Any], args: Any, types: dict[str, Any], path: str = "args",
                       complete: bool = False) -> list[dict[str, Any]]:
    """The problems of Tool arguments against its typed input ports (`complete`: every port needs a value)."""
    if not isinstance(args, dict):
        return [diag(path, "invalid_arguments", "the arguments are one object of named values")]
    out = []
    for k, v in args.items():
        if inputs and k not in inputs:
            out.append(diag(f"{path}.{k}", "unknown_argument", f"{k} is not an input of the tool"))
        elif k in inputs:
            out += [dict(d, severity="error") for d in check_value(v, {"ref": inputs[k]}, types, f"{path}.{k}")]
    for k in inputs if complete else ():
        if k not in args:
            out.append(diag(f"{path}.{k}", "missing_argument", f"the input {k} needs a value"))
    return out


def tool_problems(td: dict[str, Any], body: dict[str, Any], types: dict[str, Any]) -> list[dict[str, Any]]:
    """Typed ports, timeout and default arguments of a Tool body."""
    out = []
    if body.get("inputs") is not None and not isinstance(body["inputs"], dict):
        out.append(diag("inputs", "invalid_ports", "inputs maps port names to types"))
    inputs, result, _ = tool_ports(td, body)
    for port, t in inputs.items():
        if not grammar.ID_RE.fullmatch(str(port)):
            out.append(diag(f"inputs.{port}", "invalid_port", "a port name is an identifier"))
        if not isinstance(t, str) or not release.type_known(t, types):
            out.append(diag(f"inputs.{port}", "unknown_type", f"{t!r} is not a known type", "pick a catalog type"))
    if result is not None and (not isinstance(result, str) or not release.type_known(result, types)):
        out.append(diag("result", "unknown_type", f"{result!r} is not a known type", "pick a catalog type"))
    t = body.get("timeoutMs")
    if t is not None and not (type(t) is int and 0 < t <= MAX_TOOL_TIMEOUT_MS):
        out.append(diag("timeoutMs", "invalid_timeout", f"the timeout is 1..{MAX_TOOL_TIMEOUT_MS} ms"))
    if body.get("args") is not None:
        known = {k: v for k, v in inputs.items() if isinstance(v, str) and release.type_known(v, types)}
        out += tool_args_problems(known if len(known) == len(inputs) else {}, body["args"], types)
    return out


def realise(db, project: str, kind: str, body: dict[str, Any], key: str = "draft"):
    """The closure, release and realised definitions of a component body (a workflow or an Agent)."""
    ps, probs = pins(db, project, kind, body)
    cl = release.collect(db, kind, body, ps, key)
    probs += [dict(p, severity="error") for p in cl.problems]
    reg = None
    try:
        reg = release.build(cl, packages_root(store_file(db)), reader(db))
    except (AssertionError, KeyError, sp.PackageProblem, OSError, ValueError) as exc:
        probs.append(diag("", "unrealisable", f"the component cannot be realised: {exc}"))
    return cl, reg, ps, probs


def call_cycle(db, def_id: str, cl: Any, ps: list[tuple[str, str]] = ()) -> dict[str, Any] | None:
    """A workflow that reaches a revision of its own definition through its pinned calls (A to B to A), even when
    every pin is an immutable revision: the diagnostic naming the cycle, else None."""
    from .compose import call_path, path_text

    for rid, w in cl.workflows.items():
        if w.get("def_id") == def_id:
            name = definition(db, def_id)["name"]
            path = call_path(db, cl, def_id) or []
            return dict(diag(path[0]["site"] if path else "nodes", "call_cycle",
                             f"{name} would call itself through revision {w['number']} of its own definition: "
                             f"{path_text(name + ' (this draft)', path)}", "call another workflow, or remove the call"),
                        cycle=path)
    return None


def agent_actions(db, project: str, agent_rev: str, descs: dict[str, Any]) -> set[str]:
    """The tool actions an Agent revision holds (its Tool revisions' capability `action`, else the ref)."""
    row = _project_rev(db, project, agent_rev, "agent")
    out: set[str] = set()
    for t in (json.loads(row["body"]).get("tools") or []) if row is not None else []:
        trow = _project_rev(db, project, t, "tool")
        d = descs.get(json.loads(trow["body"]).get("capability")) if trow is not None else None
        if d is not None:
            out.add(d.get("action") or d["ref"])
    return out


def _limit_problems(db, project: str, path: str, n: dict[str, Any], descs: dict[str, Any]) -> list[dict[str, Any]]:
    """A node's call-site tool limit {tools?: [actions], maxToolCalls?: n}: on an Agent leaf or a call (its
    descendants inherit it). A limit only narrows: an Agent leaf's may name only actions the Agent holds."""
    lim, p = n["limits"], f"nodes.{path}.limits"
    if n.get("kind") not in ("agent", "workflowAgent"):
        return [diag(p, "invalid_limits", "a tool limit applies to an Agent or a call", "remove limits")]
    if not isinstance(lim, dict) or set(lim) - {"tools", "maxToolCalls"}:
        return [diag(p, "invalid_limits", "limits is {tools?: [tool actions], maxToolCalls?: n}")]
    out = []
    tools = lim.get("tools")
    if tools is not None and not (isinstance(tools, list) and all(isinstance(x, str) for x in tools)):
        out.append(diag(f"{p}.tools", "invalid_limits", "tools lists the tool actions this site allows"))
    elif tools is not None and n.get("kind") == "agent" and isinstance(n.get("handler"), str) \
            and n["handler"].startswith("agent."):
        held = agent_actions(db, project, n["handler"][6:], descs)
        for x in sorted(set(tools) - held):
            out.append(diag(f"{p}.tools", "grant_escalation", f"{x} is not a tool of this Agent: a call-site limit "
                            f"narrows the Agent's tools ({', '.join(sorted(held)) or 'none'}) and never adds one",
                            "remove it, or give the Agent the tool in a new Agent revision"))
    cap = lim.get("maxToolCalls")
    if cap is not None and not (type(cap) is int and cap >= 0):
        out.append(diag(f"{p}.maxToolCalls", "invalid_limits", "maxToolCalls is a whole number of tool calls"))
    return out


def interface_problems(iface: Any, types: dict[str, Any]) -> list[dict[str, Any]]:
    """An Agent's `interface` {inputs, outputs, outcomes}, whatever an inspector or API sends: each problem at its
    field (a value of any shape is reported, never raised on)."""
    if iface is None:
        iface = {}
    if not isinstance(iface, dict):
        return [diag("interface", "invalid_interface", "the interface maps inputs, outputs and outcomes")]
    out: list[dict[str, Any]] = []
    for side in ("inputs", "outputs"):
        spec = iface.get(side)
        if not isinstance(spec, dict):
            out.append(diag(f"interface.{side}", "invalid_interface", f"{side} maps port names to types"))
            continue
        for port, t in spec.items():
            name = t if isinstance(t, str) else t.get("type") if isinstance(t, dict) else None
            if not grammar.ID_RE.fullmatch(str(port)):
                out.append(diag(f"interface.{side}.{port}", "invalid_port", "a port name is an identifier"))
            if isinstance(t, dict) and "required" in t and not isinstance(t["required"], bool):
                out.append(diag(f"interface.{side}.{port}.required", "invalid_port", "required is true or false"))
            if not isinstance(name, str) or name not in types:
                out.append(diag(f"interface.{side}.{port}", "unknown_type",
                                f"{name!r} is not a known type" if isinstance(name, str) else "a port has a type name",
                                "create the type, or pick a catalog type"))
    oc = iface.get("outcomes")
    outs = iface.get("outputs") if isinstance(iface.get("outputs"), dict) else {}
    if not isinstance(oc, dict) or not oc:
        out.append(diag("interface.outcomes", "missing_outcomes", "declare at least one outcome"))
    else:
        for name, ports in oc.items():
            if not grammar.ID_RE.fullmatch(str(name)) or not isinstance(ports, list) \
                    or not all(isinstance(p, str) and p in outs for p in ports):
                out.append(diag(f"interface.outcomes.{name}", "invalid_outcome",
                                "an outcome is an identifier listing output ports"))
    return out


def validate_component(db, project: str, kind: str, body: Any, actor: str | None = None,
                       def_id: str | None = None) -> list[dict[str, Any]]:
    """Every diagnostic of one component body ({path, code, message, severity[, repair, line]}); `def_id` is the
    definition the body is a draft of (a workflow may not reach itself)."""
    if not isinstance(body, dict):
        return [diag("body", "invalid_body", "a component body is an object")]
    ps, out = pins(db, project, kind, body)
    types = release.known_types(db)
    pinned_types = {site[5:]: rid for site, rid in ps if site.startswith("type:")}
    for name, rid in pinned_types.items():
        types[name] = json.loads(release._rev(db, rid)["body"])["type"]
    descs = release.descriptors(db)
    if kind == "workflow":
        cl, reg, _, probs = realise(db, project, kind, body)
        out = probs
        cyc = call_cycle(db, def_id, cl, ps) if def_id else None
        if cyc is not None:
            out.append(cyc)
        if reg is not None:
            defs = {release.realised_id(rid, reg.release): release.realised_definition(cl, rid, reg.release)
                    for rid in cl.workflows}
            root = defs[release.realised_id("draft", reg.release)]
            p = grammar.validate(root, {reg.release: reg}, lambda i, r: defs.get(i) if r == 1 else None)
            names = {release.realised_id(rid, reg.release): f"{definition(db, w['def_id'])['name']} r{w['number']}"
                     for rid, w in cl.workflows.items() if w.get("def_id")}

            def readable(e: dict[str, Any], severity: str) -> dict[str, Any]:
                msg = release.site_name(e.get("message", ""))
                for wid, name in names.items():
                    msg = msg.replace(f"workflow:{wid}@1", name).replace(wid, name)
                return dict(e, message=msg, severity=severity)
            for e in [readable(e, "error") for e in p.errors] + [readable(w, "warning") for w in p.warnings]:
                if e not in out:
                    out.append(e)
        for path, n in release.handler_refs(body):
            h = n.get("handler")
            if n.get("kind") in ("task", "end", "wait") and isinstance(h, str) and h not in descs:
                out.append(diag(f"nodes.{path}.handler", "unknown_capability",
                                f"{h} is not an installed {n['kind']} capability", "pick one from the catalog"))
            if "limits" in n:
                out += _limit_problems(db, project, path, n, descs)
        from .data import site_problems  # the projection sites: a view narrows its source, units never convert
        out += [dict(d, severity="error") for d in site_problems(db, project, body, types) if d not in out]
    elif kind == "type":
        out += [dict(d, severity="error") for d in release.type_problems(body.get("type"), types)]
        if "sample" in body and not out:
            out += [dict(d, severity="error") for d in check_value(body["sample"], body.get("type"), types, "sample")]
    elif kind == "skill":
        try:
            out += sp.diagnose(body, reader(db))
        except (KeyError, TypeError, ApiError):
            out.append(diag("body", "invalid_package", "a Skill body is a package tree {root, entries}"))
    elif kind == "model":
        pd = descs.get(body.get("provider"))
        if pd is None or pd["kind"] != "provider":
            out.append(diag("provider", "unknown_provider", "select an installed provider"))
        else:
            out += model_problems(db, pd, body, types)
    elif kind == "agent":
        out += interface_problems(body.get("interface"), types)
        model = _project_rev(db, project, body.get("model"), "model")
        if model is not None and json.loads(model["body"]).get("provider") not in descs:
            out.append(diag("model", "unknown_provider", "the model's provider is not installed"))
        sec = body.get("secrets")  # opaque credential references the host resolves at use (optional)
        if sec is not None and not (isinstance(sec, list) and all(isinstance(x, str) and release.SECRET_NAME.fullmatch(x)
                                                                  for x in sec)):
            out.append(diag("secrets", "invalid_secrets", "secrets lists secret references (NAME: A-Z, 0-9 and _)",
                            "name the host's secret, never its value"))
        if body.get("workspace", "read") not in ("read", "write"):  # whether it edits a Task Force workspace
            out.append(diag("workspace", "invalid_workspace", "workspace is read or write",
                            "write lets its live CLI edit files of a Task Force attempt's workspace"))
        needs = body.get("needs")  # provider capabilities the Agent requires (optional)
        if needs is not None and not (isinstance(needs, list) and all(isinstance(x, str) for x in needs)):
            out.append(diag("needs", "invalid_needs", "needs lists provider capabilities"))
        elif needs and model is not None and json.loads(model["body"]).get("provider") in descs:
            mb = json.loads(model["body"])
            pd = descs[mb["provider"]]
            have = model_tags(pd, mb)
            lack = sorted(set(needs) - have)
            if lack:
                out.append(diag("model", "missing_capability", f"{model['name']} r{model['number']} ({pd['ref']}) lacks "
                                f"{', '.join(lack)}, which this Agent needs",
                                "select a model whose provider declares it, or remove the need"))
        if model is not None and json.loads(model["body"]).get("provider") in descs and (
                body.get("tools") or body.get("requiredTools")):
            mb = json.loads(model["body"])
            if not modelspec.spec(descs[mb["provider"]], mb)["toolSupport"]:
                out.append(diag("tools", "tools_unsupported", f"{model['name']} r{model['number']} ({mb['provider']}) "
                                f"has no tool support, so it cannot call the Tools this Agent binds",
                                "bind a Model with tool support, or remove the Tools"))
        from . import access
        out += access.agent_problems(db, project, body, def_id)
        out += _source_pin_problems(body)
        out += [p for p in agentsmd_problems(db, project, body) if not p["path"].startswith("agentsMd.files[")
                and not p["path"].startswith("agentsMd.inherited[")]
        if not out:
            _, reg, _, probs = realise(db, project, kind, body)
            out += probs
    elif kind == "tool":
        td = descs.get(body.get("capability"))
        if td is None or td["kind"] != "tool":
            out.append(diag("capability", "unknown_capability", "select an installed tool capability"))
        else:
            scope = body.get("scope", "read")
            if scope not in ("read", "write"):
                out.append(diag("scope", "invalid_scope", "scope is read or write"))
            if scope == "write" and td.get("effect") != "write":
                out.append(diag("scope", "grant_escalation", "the capability does not permit writes"))
            if scope == "write" and actor is not None and "admin" not in caps(db, actor, project):
                out.append(diag("scope", "unauthorized_write", "only a project admin may define a write tool"))
            out += tool_problems(td, body, types)
            from . import access
            out += access.tool_problems(body)
            out += _source_pin_problems(body, td)
    elif kind == "policy":
        allow = body.get("allow")  # omitted: the host ceiling; an empty list: nothing
        if allow is not None and not isinstance(allow, list):
            out.append(diag("allow", "invalid_policy", "allow is a list of grants"))
        else:
            for g in allow or []:
                if g in FORBIDDEN_GRANTS or g not in HOST_GRANTS:
                    out.append(diag("allow", "grant_escalation", f"grant {g} is wider than the local host profile"))
        from . import access
        out += access.policy_problems(body, db, project)
        b = body.get("budget")
        if b is not None and not (type(b) is int and 0 < b <= MAX_BUDGET):
            out.append(diag("budget", "invalid_budget", f"budget is 1..{MAX_BUDGET} activations"))
    elif kind == "role":
        if not isinstance(body.get("tools", []), list):
            out.append(diag("tools", "invalid_role", "tools is a list of tool revisions"))
    elif kind == "source":
        out += folders.problems(body)
    elif kind == "agentsmd":
        from . import agentsmd
        out += agentsmd.body_problems(body)
    return out


def _source_pin_problems(body: dict[str, Any], td: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """A Tool or Agent pins Sources as a list of Source revisions; a Tool may pin them only when its operation reads
    Sources (`sources: true` of its descriptor)."""
    pins = body.get("sources")
    if pins is None:
        return []
    if not isinstance(pins, list):
        return [diag("sources", "invalid_sources", "sources is a list of Source revisions")]
    if pins and td is not None and not td.get("sources"):
        return [diag("sources", "unused_sources", f"{td['ref']} reads no Source, so it cannot use the pinned Sources",
                     "pick a source operation (source.list, source.read, source.search), or remove the Sources")]
    return []


def validate_draft(db, actor: str, draft_id: str) -> dict[str, Any]:
    row = draft_row(db, actor, draft_id)
    kind = definition(db, row["def_id"])["kind"]
    diags = validate_component(db, row["project_id"], kind, loads(row["body"]), actor, row["def_id"])
    return {"draft": draft_id, "generation": row["generation"], "valid": not errors_of(diags), "diagnostics": diags}


# ====================================================================== revisions
def freeze(db, actor: str, draft_id: str, body: dict[str, Any]) -> dict[str, Any]:
    """Freeze a draft into the next immutable revision with its exact pins (identical content: the same revision)."""
    row = draft_row(db, actor, draft_id, "edit")

    def make():
        if body.get("generation") != row["generation"]:
            raise conflict(f"draft generation is {row['generation']}", "stale_generation", generation=row["generation"])
        d = definition(db, row["def_id"])
        content = loads(row["body"])
        fresh = with_inherited(db, row["project_id"], d["kind"], content)
        if fresh != content:  # (the draft then equals the revision it froze)
            content = fresh
            db.execute("UPDATE draft SET body=? WHERE draft_id=?", (canonical(content), draft_id))
        diags = validate_component(db, row["project_id"], d["kind"], content, actor, row["def_id"])
        if errors_of(diags):
            raise rejected("the draft has errors", "invalid", diags)
        res = publish_revision(db, actor, d, content, loads(row["layout"]), str(body.get("note") or ""))
        db.execute("UPDATE draft SET base_rev=? WHERE draft_id=?", (res["revision"], draft_id))  # it now equals it
        return dict(res, diagnostics=diags)
    return receipt(db, actor, "freeze:" + draft_id, body.get("requestId"), strip_key(body), make)


def publish_revision(db, actor: str, d, content: dict[str, Any], layout: dict[str, Any], note: str = "",
                     refresh: bool = True) -> dict[str, Any]:
    """`refresh`: an Agent that inherits the project's AGENTS.md files pins those of now (an import keeps its own)."""
    if refresh:
        fresh = with_inherited(db, d["project_id"], d["kind"], content)
        if fresh != content:  # the refreshed pins are checked as they are published, whoever froze them
            errs = errors_of(agentsmd_problems(db, d["project_id"], fresh))
            if errs:
                raise rejected(f"the AGENTS.md files {d['name']} would be given have errors", "invalid", errs)
            content = fresh
    ps, _ = pins(db, d["project_id"], d["kind"], content)
    dg = digest_of({"kind": d["kind"], "body": content, "pins": ps})
    found = db.execute("SELECT rev_id, number FROM revision WHERE def_id=? AND digest=?", (d["def_id"], dg)).fetchone()
    if found:
        return {"revision": found["rev_id"], "number": found["number"], "digest": dg, "created": False,
                "definition": d["def_id"]}
    n = db.execute("SELECT coalesce(max(number),0)+1 FROM revision WHERE def_id=?", (d["def_id"],)).fetchone()[0]
    rid = "rv_" + new_id()[:16]
    seq = tick(db)
    db.execute("INSERT INTO revision(rev_id,def_id,project_id,number,body,digest,layout,created_by,created_seq,note) "
               "VALUES(?,?,?,?,?,?,?,?,?,?)", (rid, d["def_id"], d["project_id"], n, canonical(content), dg,
                                               canonical(layout or {}), actor, seq, note))
    for site, dep in ps:
        db.execute("INSERT INTO dependency(rev_id,site,dep_rev) VALUES(?,?,?)", (rid, site, dep))
    return {"revision": rid, "number": n, "digest": dg, "created": True, "definition": d["def_id"]}


def revision_row(db, actor: str, rev_id: Any):
    row = release._rev(db, rev_id) if isinstance(rev_id, str) else None
    if row is None:
        raise missing("revision not found")
    require_cap(db, actor, row["project_id"], "read")
    from . import access
    access.require_visible(db, actor, row["project_id"], row["def_id"])
    return row


def get_revision(db, actor: str, rev_id: str) -> dict[str, Any]:
    r = revision_row(db, actor, rev_id)
    d = definition(db, r["def_id"])
    out = {"revision": r["rev_id"], "definition": r["def_id"], "project": r["project_id"], "kind": d["kind"],
           "name": d["name"], "number": r["number"], "digest": r["digest"], "body": loads(r["body"]),
           "layout": loads(r["layout"]), "archived": bool(d["archived"]), "note": r["note"],
           "pins": [{"site": s, "revision": dep} for s, dep in release._pins(db, rev_id)]}
    if d["kind"] == "skill":
        out["skill"] = {"identity": sp.identity(out["body"]), "meta": skill_meta(db, out["body"]),
                        "diagnostics": sp.diagnose(out["body"], reader(db))}
    return out


def skill_file(db, actor: str, owner: str, path: str, draft: bool = False) -> dict[str, Any]:
    """One file of a Skill revision or draft (`skill_packages.file_view`)."""
    if draft:
        row = draft_row(db, actor, owner)
        tree = loads(row["body"])
    else:
        tree = loads(revision_row(db, actor, owner)["body"])
    try:
        return sp.file_view(tree, path, reader(db))
    except sp.PackageProblem as exc:
        raise ApiError(exc.status, exc.code, str(exc), exc.details) from None


def catalog(db, actor: str, project: str, kind: str | None = None, q: str | None = None,
            include_archived: bool = False) -> list[dict[str, Any]]:
    require_cap(db, actor, project, "read")
    from . import access, categories
    out, hidden = [], access.hidden(db, actor, project)
    filed = categories.of_project(db, project)
    for d in db.execute("SELECT * FROM definition WHERE project_id=? ORDER BY created_seq", (project,)).fetchall():
        if d["def_id"] in hidden or (kind and d["kind"] != kind) or (q and q.lower() not in d["name"].lower()) or (d["archived"] and not include_archived):
            continue
        revs = [{"revision": r["rev_id"], "number": r["number"], "digest": r["digest"]} for r in
                db.execute("SELECT rev_id,number,digest FROM revision WHERE def_id=? ORDER BY number", (d["def_id"],))]
        out.append({"definition": d["def_id"], "kind": d["kind"], "name": d["name"], "archived": bool(d["archived"]),
                    "category": filed.get(d["def_id"]), "revisions": revs})
    return out


def definition_view(db, actor: str, def_id: str, number: int | None = None) -> dict[str, Any]:
    """One definition as an editor opens it: its revisions, the actor's open draft of it (if any) and the body and
    layout of revision `number` (default: the latest; none for a definition that was never frozen)."""
    d = definition(db, def_id)
    require_cap(db, actor, d["project_id"], "read")
    from . import access
    access.require_visible(db, actor, d["project_id"], def_id)
    revs = db.execute("SELECT * FROM revision WHERE def_id=? ORDER BY number", (def_id,)).fetchall()
    pick = next((r for r in revs if r["number"] == number), None) if number is not None else (revs[-1] if revs else None)
    if number is not None and pick is None:
        raise missing(f"{d['name']} has no revision {number}")
    dr = db.execute("SELECT * FROM draft WHERE def_id=? AND owner=? AND discarded=0 ORDER BY updated_seq DESC",
                    (def_id, actor)).fetchone()
    return {"definition": def_id, "project": d["project_id"], "kind": d["kind"], "name": d["name"],
            "archived": bool(d["archived"]),
            "revisions": [{"revision": r["rev_id"], "number": r["number"], "digest": r["digest"], "note": r["note"]}
                          for r in revs],
            "revision": pick["rev_id"] if pick else None, "number": pick["number"] if pick else None,
            "body": loads(pick["body"]) if pick else None, "layout": loads(pick["layout"]) if pick else None,
            "draft": draft_view(db, dr) if dr else None}


def check_body(db, actor: str, project: str, kind: str, body: Any, def_id: str | None = None) -> dict[str, Any]:
    """The diagnostics of a component body that is not saved (an editor's working copy)."""
    require_cap(db, actor, project, "read")
    if kind not in KINDS:
        raise bad("kind must be one of " + ", ".join(KINDS), location="kind")
    if def_id is not None and definition(db, def_id)["project_id"] != project:
        raise rejected("the definition belongs to another project", "cross_project", location="definition")
    if kind == "skill" and isinstance(body, dict) and ("files" in body or "ops" in body):
        # a file set or the editor's operations: diagnosed as the tree they make, nothing is stored
        origin = None
        if "ops" in body and def_id is not None:
            last = db.execute("SELECT body FROM revision WHERE def_id=? ORDER BY number DESC LIMIT 1", (def_id,)).fetchone()
            origin = json.loads(last[0]) if last else None
        try:
            tree, blobs = build_skill_tree(db, body, origin)
        except ApiError as exc:
            return {"valid": False, "diagnostics": [diag(exc.location or "body", exc.code, exc.message)]}
        read = reader(db)
        diags = sp.diagnose(tree, lambda dg: blobs[dg] if dg in blobs else read(dg))
    else:
        diags = validate_component(db, project, kind, body, actor, def_id)
    return {"valid": not errors_of(diags), "diagnostics": diags}


def palette(db, actor: str, project: str, agents: list[str] | None = None) -> dict[str, Any]:
    """What a project's workflow graph may use, as the canvas reads a registry release (`NativeRegistry.describe`):
    every installed task, wait and End capability, the latest revision of each of the project's Agents (`agent.<rev>`;
    `latest` lists them: what the Agents category offers), the exact older revisions `agents` names (the ones an open
    graph still pins, so a saved old pin or an Undo shows its own ports; a revision that is not one of this project's
    visible Agents is left out) and every type (the catalog's and the project's latest revisions). Realised like a run's release, so the ports
    shown are the ports that run. An Agent hidden from the actor is not offered; one whose Skill's bytes are gone is
    not offered either (`unavailable` names the Skill revisions; the canvas still opens and no run reaches them)."""
    require_cap(db, actor, project, "read")
    from . import access
    hidden = access.hidden(db, actor, project)
    nodes: dict[str, Any] = {}
    for ref, desc in release.descriptors(db).items():
        if desc["kind"] in ("task", "end", "wait"):
            nodes[f"c{len(nodes)}"] = {"kind": desc["kind"], "handler": ref}
    for row in db.execute("SELECT r.rev_id, d.def_id FROM revision r JOIN definition d USING(def_id) WHERE d.project_id=? "
                          "AND d.kind='agent' AND d.archived=0 AND r.number=(SELECT max(number) FROM revision WHERE "
                          "def_id=d.def_id) ORDER BY d.created_seq", (project,)):
        if row[1] not in hidden:
            nodes[f"a{len(nodes)}"] = {"kind": "agent", "handler": release.agent_handler_name(row[0])}
    latest = [n["handler"] for n in nodes.values() if n["kind"] == "agent"]
    for rev in dict.fromkeys(agents or []):
        r = _project_rev(db, project, rev, "agent")
        h = release.agent_handler_name(rev) if r is not None else None
        if h and h not in latest and r["def_id"] not in hidden:
            nodes[f"a{len(nodes)}"] = {"kind": "agent", "handler": h}
    body = {"nodes": nodes, "data": {}}
    ps, _ = pins(db, project, "workflow", body)
    cl = release.collect(db, "workflow", body, ps, "palette")
    reg = release.build(cl, packages_root(store_file(db)), reader(db), history=True)
    out = reg.describe()
    out["unavailable"] = list(reg.metadata.get("unavailable") or [])
    for row in db.execute("SELECT d.name, r.body FROM revision r JOIN definition d USING(def_id) WHERE d.project_id=? AND "
                          "d.kind='type' AND r.number=(SELECT max(number) FROM revision WHERE def_id=d.def_id)",
                          (project,)):
        out["types"].setdefault(row[0], json.loads(row[1])["type"])
    out["release"] = "studio@1"
    out["latest"] = latest
    calls = []
    for row in db.execute("SELECT d.def_id, d.name, r.number, r.body FROM revision r JOIN definition d USING(def_id) WHERE "
                          "d.project_id=? AND d.kind='workflow' AND d.archived=0 AND r.number=(SELECT max(number) FROM "
                          "revision WHERE def_id=d.def_id) ORDER BY d.created_seq", (project,)):
        face = grammar.interface_of(json.loads(row["body"])) if row["def_id"] not in hidden else None
        if face:
            ins, outs, returns = face
            calls.append({"id": row["def_id"], "revision": row["number"], "title": row["name"],
                          "inputs": [{"name": k, "type": t} for k, t in ins.items()],
                          "outputs": [{"name": k, "type": t} for k, t in outs.items()], "returns": returns})
    out["calls"] = calls
    return out


def reverse_dependencies(db, actor: str, rev_id: str) -> dict[str, Any]:
    r = revision_row(db, actor, rev_id)
    from . import access
    out = []
    for row in db.execute("SELECT d.rev_id, d.site, r.project_id, r.def_id, r.number, df.name, df.kind FROM dependency d "
                          "JOIN revision r ON r.rev_id=d.rev_id JOIN definition df ON df.def_id=r.def_id "
                          "WHERE d.dep_rev=? ORDER BY r.created_seq", (r["rev_id"],)):
        # a caller the actor may not see leaves no trace: no name, no count, no flag
        if "read" not in caps(db, actor, row["project_id"]) or row["def_id"] in access.hidden(db, actor, row["project_id"]):
            continue
        out.append({"revision": row["rev_id"], "definition": row["def_id"], "number": row["number"], "name": row["name"],
                    "kind": row["kind"], "site": row["site"]})
    return {"revision": rev_id, "dependents": out}


def archive(db, actor: str, def_id: str, archived: bool = True) -> dict[str, Any]:
    d = definition(db, def_id)
    require_cap(db, actor, d["project_id"], "edit")
    db.execute("UPDATE definition SET archived=? WHERE def_id=?", (1 if archived else 0, def_id))
    return {"definition": def_id, "archived": bool(archived)}


# ====================================================================== typed run inputs
def freeze_input(db, actor: str, body: dict[str, Any]) -> dict[str, Any]:
    """Freeze one typed run input: a named type of the catalog or the project (pinned at its latest revision)."""
    project = body.get("project")
    require_cap(db, actor, project, "run")

    def make():
        port, t = body.get("port"), body.get("type")
        if not (isinstance(port, str) and grammar.ID_RE.fullmatch(port)):
            raise bad("port is an identifier", location="port")
        from . import message_items

        types = release.known_types(db)
        mixed = message_items.is_mixed(db, t)  # (the catalog MixedMessage only, never a project type)
        provenance: dict[str, Any] = dict(body.get("provenance") or {})
        provenance.pop("typeRevision", None)  # (recorded below for a project type only: never the caller's)
        provenance.pop("typePins", None)
        if isinstance(t, str) and t not in types:
            rid = latest_type(db, project, t)
            if rid is None:
                raise rejected(f"{t} is not a type of this project or the catalog", "unknown_type", location="type")
            provenance["typeRevision"] = rid
            ps, _ = pins(db, project, "type", json.loads(release._rev(db, rid)["body"]))
            used = {}
            for site, dep in [*ps, (f"type:{t}", rid)]:
                types[site[5:]] = json.loads(release._rev(db, dep)["body"])["type"]
                used[site[5:]] = dep
            provenance["typePins"] = used  # every type revision the value was checked under (units included)
        if not isinstance(t, str) or t not in types:
            raise rejected("type names a type of this project or the catalog", "unknown_type", location="type")
        # a MixedMessage's items: documents kept inline, pictures by digest (their bytes stored below)
        value, blobs = message_items.normalize(body.get("value"), mixed)
        problems = check_value(value, {"ref": t}, types, port)
        if problems:
            raise rejected(problems[0]["message"], problems[0]["code"], problems, location=problems[0]["path"] or port)
        raw = canonical(value)
        if len(raw) > (message_items.VALUE_LIMIT if mixed else RUN_INPUT_LIMIT):
            raise bad("input too large", location="value")
        origin = body.get("origin", "input")
        if origin not in ("input", "message", "correction"):
            raise bad("origin is input, message or correction", location="origin")
        base = body.get("baseVersion")
        if base is not None and not db.execute("SELECT 1 FROM input_version WHERE ver_id=? AND project_id=?",
                                               (base, project)).fetchone():
            raise missing("base version not found")
        message_items.store(db, blobs)
        vid = "iv_" + new_id()[:16]
        # a project type's revisions: the same number under another definition is another input (a version
        # stored before carries the digest it had)
        dg = digest_of({"type": t, "value": value, **({"typePins": provenance["typePins"]}
                                                         if "typePins" in provenance else {})})
        db.execute("INSERT INTO input_version(ver_id,project_id,port,type,value,digest,origin,base_ver,provenance,"
                   "created_by,created_seq) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                   (vid, project, port, t, raw, dg, origin, base, canonical(provenance), actor, tick(db)))
        return {"inputVersion": vid, "digest": dg, "port": port, "type": t}
    return receipt(db, actor, "input", body.get("requestId"), strip_key(body), make)


# ====================================================================== local source collections
SOURCE_PATH = re.compile(r"[a-z0-9][a-z0-9_./-]{0,159}")


def add_sources(db, actor: str, project: str, body: dict[str, Any]) -> dict[str, Any]:
    """Append rows to the project's read-only local source collection in one transaction (the operator's change of
    an external source observation; runs never write it). A row is {path, revision, scope, text, label?}; a new
    revision of a path becomes its current one (the current revision is the highest one: rows are append-only). A row
    is immutable: the same (path, revision) again must be identical."""
    require_cap(db, actor, project, "admin")

    def make():
        rows = body.get("rows")
        if not isinstance(rows, list) or not rows:
            raise bad("rows is a non-empty list", location="rows")
        out = []
        seq = tick(db)
        for i, r in enumerate(rows):
            if not (isinstance(r, dict) and isinstance(r.get("path"), str) and SOURCE_PATH.fullmatch(r["path"])
                    and type(r.get("revision")) is int and r["revision"] > 0 and isinstance(r.get("text"), str)
                    and isinstance(r.get("scope"), str)):
                raise bad("a row is {path, revision > 0, scope, text, label?}", location=f"rows[{i}]")
            label = r.get("label")
            if label is None:
                prev = db.execute("SELECT body FROM source_doc WHERE project_id=? AND doc_id=? ORDER BY version DESC",
                                  (project, r["path"])).fetchone()
                label = json.loads(prev[0]).get("label") if prev else None
            doc = {"path": r["path"], "revision": r["revision"], "scope": r["scope"], "text": r["text"],
                   "label": label or r["path"]}
            dg = hashlib.sha256(r["text"].encode()).hexdigest()
            have = db.execute("SELECT digest FROM source_doc WHERE project_id=? AND doc_id=? AND version=?",
                              (project, r["path"], r["revision"])).fetchone()
            if have is not None:
                if have[0] != dg:
                    raise conflict(f"{r['path']}@{r['revision']} exists with other text", "source_conflict")
                continue
            db.execute("INSERT INTO source_doc(project_id,doc_id,version,body,digest,installed_seq) VALUES(?,?,?,?,?,?)",
                       (project, r["path"], r["revision"], canonical(doc), dg, seq))
            out.append({"path": r["path"], "revision": r["revision"], "sha256": dg})
        return {"added": out, "seq": seq}
    return receipt(db, actor, "sources", body.get("requestId"), {"project": project, **strip_key(body)}, make)


# the current revision of a source path: its highest version (`source_doc` is append-only)
_NEWEST = "SELECT max(version) FROM source_doc n WHERE n.project_id=s.project_id AND n.doc_id=s.doc_id"


def sources(db, actor: str, project: str) -> dict[str, Any]:
    require_cap(db, actor, project, "read")
    return {"sources": [dict(json.loads(r["body"]), sha256=r["digest"], current=bool(r["current"])) for r in db.execute(
        f"SELECT *, version=({_NEWEST}) AS current FROM source_doc s WHERE project_id=? ORDER BY doc_id, version",
        (project,))]}


def source_doc(db, project: str, path: str, revision: int | None = None) -> dict[str, Any] | None:
    """One source revision of a project (the current one when `revision` is None)."""
    if revision is None:
        row = db.execute("SELECT body, digest FROM source_doc WHERE project_id=? AND doc_id=? ORDER BY version DESC",
                         (project, path)).fetchone()
    else:
        row = db.execute("SELECT body, digest FROM source_doc WHERE project_id=? AND doc_id=? AND version=?",
                         (project, path, revision)).fetchone()
    return dict(json.loads(row[0]), sha256=row[1]) if row else None


def current_sources(db, project: str, prefix: str) -> list[dict[str, Any]]:
    return [dict(json.loads(r[0]), sha256=r[1]) for r in db.execute(
        f"SELECT body, digest FROM source_doc s WHERE project_id=? AND version=({_NEWEST}) AND substr(doc_id,1,?)=? "
        "ORDER BY doc_id",
        (project, len(prefix), prefix))]


def install_packs(db, actor: str, packs: list[str]) -> dict[str, Any]:
    """Install further capability packs of this build into the store's catalog (an operator action)."""
    if not db.execute("SELECT 1 FROM project_grant WHERE principal_id=? AND capability='admin' AND revoked=0",
                      (actor,)).fetchone():
        raise forbidden("only a project admin may install capability packs")
    known = available_packs()
    for p in packs:
        if p not in known:
            raise missing(f"{p} is not a capability pack of this build ({', '.join(known)})")
    # catalog type names are store-wide and win over a project's: a type the packs would add under a name a project
    # already owns is refused before anything is installed (an installed one stays as it is)
    have = {r[0] for r in db.execute("SELECT ref FROM capability WHERE kind='type'")}
    added = sorted({n for p in packs for n in json.loads((CATALOG_DIR / f"{p}.json").read_bytes()).get("types", {})}
                   - have)
    owners = db.execute(f"SELECT DISTINCT d.name, p.name FROM definition d JOIN project p USING(project_id) "
                        f"WHERE d.kind='type' AND d.name IN ({','.join('?' * len(added))}) ORDER BY d.name, p.name",
                        added).fetchall() if added else []
    if owners:
        raise conflict("the packs would add catalog types that projects already define: "
                       + "; ".join(f"{n} (project {proj})" for n, proj in owners)
                       + ". This store keeps its project types as they are; install the packs in a separate store",
                       "type_name_conflict",
                       types=sorted({r[0] for r in owners}))
    try:
        installed = install_catalog(db, tuple(packs))
    except InterfaceChanged as exc:
        raise conflict(f"{exc}: this store's pack is from a build whose interfaces this build changed; its projects "
                       "keep running as they are, a project of this build needs a new store", "pack_conflict") from None
    return {"installed": installed, "packs": installed_packs(db)}


def available_packs() -> list[str]:
    return sorted(p.stem for p in CATALOG_DIR.glob("*.json"))


def installed_packs(db) -> list[dict[str, Any]]:
    return [{"pack": r[0], "catalogSha256": r[1]} for r in
            db.execute("SELECT pack, catalog_digest FROM domain_pack ORDER BY pack")]


def input_version(db, actor: str, ver_id: str) -> dict[str, Any]:
    row = db.execute("SELECT * FROM input_version WHERE ver_id=?", (ver_id,)).fetchone()
    if row is None:
        raise missing("input version not found")
    require_cap(db, actor, row["project_id"], "read")
    return {"inputVersion": row["ver_id"], "project": row["project_id"], "port": row["port"], "type": row["type"],
            "value": loads(row["value"]), "digest": row["digest"], "origin": row["origin"], "baseVersion": row["base_ver"],
            "provenance": loads(row["provenance"])}


# ====================================================================== sessions
_LOCKS: dict[str, threading.RLock] = {}
_GUARD = threading.Lock()


def lock_for(path: Path, lock: Any = None) -> Any:
    if lock is not None:
        return lock
    with _GUARD:
        return _LOCKS.setdefault(str(Path(path).resolve()), threading.RLock())


class Session:
    """One short store transaction per call. Writes in one process are serialised by the store's lock (the same lock
    the reused engine's `Database` takes, when one is given), so a Studio write never waits on SQLite's busy timer."""

    def __init__(self, path: Path, lock: Any = None):
        self.path = Path(path)
        self.lock = lock_for(self.path, lock)

    def write(self, fn, *args):
        with self.lock, connection(self.path) as db, atomic(db):
            return fn(db, *args)

    def read(self, fn, *args):
        with connection(self.path) as db:
            db.execute("BEGIN")
            try:
                return fn(db, *args)
            finally:
                db.rollback()

    @contextmanager
    def reading(self):
        with connection(self.path) as db:
            db.execute("BEGIN")
            try:
                yield db
            finally:
                db.rollback()


__all__ = ["Session", "ApiError"]
