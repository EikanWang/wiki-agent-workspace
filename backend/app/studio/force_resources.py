"""Task Forces: the resources a worker is told about (machines, documentation, knowledge bases, hardware, other).

A Resource is {id, kind, name, description?, reference?, machine?, source?, path?}. By default it is a reference
only: its name, description and reference are given to the worker as text, nothing is fetched. Two explicit
bindings do more:

- `machine` (kind `machine` only): the worker runs on that registered machine (`machine.for_launch`, checked at
  dispatch) instead of the workflow's assignment; one per worker, scratch workspace only.
- `source` + `path` (kind `docs` or `knowledge` only): the text of ONE file inside that frozen project Source
  revision (`sources.read_file`, its filters applying) is given to the worker at attempt dispatch, cut to
  `MAX_CHARS` characters; at most `MAX_FILES` per worker.

Resources come from three layers: the defaults of a Role revision (`roleResources` of the library, keyed by
revision), the template's override and the pool slot's override (`slotResources` of a pool, keyed by the 1-based
slot). An override {add?, remove?} keeps what it inherits except the removed ids and appends `add`.
"""

from __future__ import annotations

import copy
import re
from typing import Any

from .service import bad, rejected

KINDS = ("machine", "docs", "knowledge", "hardware", "other")
FILE_KINDS = ("docs", "knowledge")
FIELDS = ("id", "kind", "name", "description", "reference", "machine", "source", "path")
ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
MACHINE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,62}")
SLOT = re.compile(r"[1-9][0-9]{0,1}")
MAX_NAME, MAX_DESCRIPTION, MAX_REFERENCE, MAX_PATH = 120, 2000, 512, 512
MAX_RESOURCES, MAX_FILES, MAX_MACHINES, MAX_CHARS = 16, 4, 1, 4000
MAX_REMOVE = 2 * MAX_RESOURCES


# ====================================================================== the effective list
def _apply(inherited: list[dict[str, Any]], override: Any) -> list[dict[str, Any]]:
    if not isinstance(override, dict):
        return inherited
    gone = {r for r in override.get("remove") or [] if isinstance(r, str)}
    add = [r for r in override.get("add") or [] if isinstance(r, dict)]
    fresh = {r.get("id") for r in add}
    return [r for r in inherited if r.get("id") not in gone and r.get("id") not in fresh] + add


def effective(library: dict[str, Any], template: dict[str, Any], pool: dict[str, Any] | None = None,
              slot: int | None = None) -> list[dict[str, Any]]:
    """The resources of a worker on `template` (in `pool` slot `slot` when given): the defaults of the template's
    Role revision in `library` (a catalog or a launch snapshot), then the template's override, then the slot's.
    A copy; the library is not changed."""
    by_role = library.get("roleResources") if isinstance(library, dict) else None
    out = list((by_role or {}).get(template.get("role"), []) or []) if isinstance(by_role, dict) else []
    out = _apply([r for r in out if isinstance(r, dict)], template.get("resources"))
    if pool is not None and slot is not None:
        slots = pool.get("slotResources")
        if isinstance(slots, dict):
            out = _apply(out, slots.get(str(slot)))
    return copy.deepcopy(out)


# ====================================================================== validation
def _str(v: Any, where: str, limit: int, required: bool = False) -> str:
    if not isinstance(v, str) or len(v) > limit or "\0" in v or (required and not v.strip()):
        raise bad(f"{where} is {'1 to' if required else 'up to'} {limit} characters", location=where)
    return v.strip()


def _path(v: Any, where: str) -> str:
    ok = (isinstance(v, str) and 0 < len(v) <= MAX_PATH and "\0" not in v and "\\" not in v
          and not v.startswith("/") and v == v.strip())
    parts = v.split("/") if ok else []
    if not ok or any(p in ("", ".", "..") for p in parts):
        raise bad(f"{where} is the relative path of one file inside the source (no '..', no leading '/')",
                  "invalid_path", location=where)
    return v


def resource(r: Any, at: str) -> dict[str, Any]:
    """A Resource checked and normalized (trimmed text, empty optional fields left out)."""
    if not isinstance(r, dict):
        raise bad(f"{at} is an object", location=at)
    extra = sorted(set(r) - set(FIELDS))
    if extra:
        raise bad(f"{at}.{extra[0]} is not a resource field", location=f"{at}.{extra[0]}")
    if not (isinstance(r.get("id"), str) and ID.fullmatch(r["id"])):
        raise bad(f"{at}.id is 1-64 letters, digits, '-' or '_'", "invalid_id", location=f"{at}.id")
    if r.get("kind") not in KINDS:
        raise bad(f"{at}.kind is one of {', '.join(KINDS)}", location=f"{at}.kind")
    out = {"id": r["id"], "kind": r["kind"], "name": _str(r.get("name"), f"{at}.name", MAX_NAME, required=True)}
    for k, limit in (("description", MAX_DESCRIPTION), ("reference", MAX_REFERENCE)):
        if r.get(k) is not None:
            v = _str(r[k], f"{at}.{k}", limit)
            if v:
                out[k] = v
    if r.get("machine") is not None:
        if out["kind"] != "machine":
            raise rejected(f"{at}: only a machine resource names a machine to run on", "resource_binding",
                           location=f"{at}.machine")
        if not (isinstance(r["machine"], str) and MACHINE.fullmatch(r["machine"])):
            raise bad(f"{at}.machine is the name of a registered machine", location=f"{at}.machine")
        out["machine"] = r["machine"]
    has_source, has_path = r.get("source") is not None, r.get("path") is not None
    if has_source or has_path:
        if out["kind"] not in FILE_KINDS:
            raise rejected(f"{at}: only a {' or '.join(FILE_KINDS)} resource includes a file", "resource_binding",
                           location=f"{at}.source")
        if not (has_source and has_path):
            raise rejected(f"{at}: a file binding gives both source and path", "resource_binding",
                           location=f"{at}.{'path' if has_source else 'source'}")
        if not (isinstance(r["source"], str) and ID.fullmatch(r["source"])):
            raise bad(f"{at}.source is a Source revision of this project", location=f"{at}.source")
        out["source"], out["path"] = r["source"], _path(r["path"], f"{at}.path")
    return out


def _unique(items: list[dict[str, Any]], at: str) -> None:
    ids = [r["id"] for r in items]
    if len(set(ids)) != len(ids):
        dup = next(i for i in ids if ids.count(i) > 1)
        raise rejected(f"{at}: resource id {dup} is used twice", "duplicate_id", location=at)


def resources(v: Any, at: str) -> list[dict[str, Any]]:
    if not isinstance(v, list) or len(v) > MAX_RESOURCES:
        raise bad(f"{at} is a list of at most {MAX_RESOURCES} resources", location=at)
    out = [resource(r, f"{at}.{i}") for i, r in enumerate(v)]
    _unique(out, at)
    return out


def override(v: Any, at: str) -> dict[str, Any]:
    """A ResourceOverride {add?, remove?} checked and normalized ({} when it changes nothing)."""
    if not isinstance(v, dict):
        raise bad(f"{at} is an object {{add?, remove?}}", location=at)
    extra = sorted(set(v) - {"add", "remove"})
    if extra:
        raise bad(f"{at}.{extra[0]} is not an override field", location=f"{at}.{extra[0]}")
    out: dict[str, Any] = {}
    add = resources(v.get("add", []), f"{at}.add")
    remove = v.get("remove", [])
    if not (isinstance(remove, list) and len(remove) <= MAX_REMOVE
            and all(isinstance(x, str) and ID.fullmatch(x) for x in remove)):
        raise bad(f"{at}.remove is a list of at most {MAX_REMOVE} resource ids", location=f"{at}.remove")
    if add:
        out["add"] = add
    if remove:
        out["remove"] = list(dict.fromkeys(remove))
    return out


def role_resources(v: Any, at: str = "roleResources") -> dict[str, list[dict[str, Any]]]:
    """`roleResources` checked and normalized: role revision -> its default resources (empty lists left out)."""
    if not isinstance(v, dict):
        raise bad(f"{at} maps a Role revision to its resources", location=at)
    out = {}
    for rev in sorted(v, key=str):
        if not (isinstance(rev, str) and ID.fullmatch(rev)):
            raise bad(f"{at}: a key is a Role revision", location=at)
        items = resources(v[rev], f"{at}.{rev}")
        _bounds(items, f"{at}.{rev}")
        if items:
            out[rev] = items
    return out


def slot_resources(v: Any, at: str, slots: int) -> dict[str, dict[str, Any]]:
    """A pool's `slotResources` checked and normalized: slot "1".."slots" -> its override (empty ones left out)."""
    if not isinstance(v, dict):
        raise bad(f"{at} maps a slot number to a resource override", location=at)
    out = {}
    for slot in sorted(v, key=lambda s: (len(str(s)), str(s))):
        where = f"{at}.{slot}"
        if not (isinstance(slot, str) and SLOT.fullmatch(slot) and int(slot) <= slots):
            raise bad(f"{where}: a slot is 1..{slots}", location=where)
        o = override(v[slot], where)
        if o:
            out[slot] = o
    return out


def _bounds(items: list[dict[str, Any]], at: str, workspace: str | None = None) -> None:
    if len(items) > MAX_RESOURCES:
        raise rejected(f"{at}: a worker has at most {MAX_RESOURCES} resources", "too_many_resources", location=at)
    if sum(1 for r in items if "path" in r) > MAX_FILES:
        raise rejected(f"{at}: a worker includes at most {MAX_FILES} files", "too_many_files", location=at)
    machines = [r for r in items if "machine" in r]
    if len(machines) > MAX_MACHINES:
        raise rejected(f"{at}: a worker runs on at most one machine", "too_many_machines", location=at)
    if machines and workspace is not None and workspace != "scratch":
        raise rejected(f"{at}: a worker on a machine works in a scratch folder only", "machine_workspace",
                       location=at)


def check(library: dict[str, Any], template: dict[str, Any], at: str, pool: dict[str, Any] | None = None,
          slot: int | None = None) -> list[dict[str, Any]]:
    """The effective resources of one worker, refused when they break the per-worker bounds: unique ids (an added
    id the worker inherits and does not remove collides), at most MAX_RESOURCES, MAX_FILES files and one machine,
    a machine only in a scratch workspace."""
    layers = [template.get("resources") or {}]
    if pool is not None and slot is not None:
        layers.append((pool.get("slotResources") or {}).get(str(slot)) or {})
    inherited = effective(library, {"role": template.get("role")})
    for o in layers:
        kept = {r["id"] for r in inherited if r["id"] not in set(o.get("remove") or [])}
        clash = next((r["id"] for r in o.get("add") or [] if r["id"] in kept), None)
        if clash is not None:
            raise rejected(f"{at}: resource id {clash} is already inherited (remove it first)", "duplicate_id",
                           location=at)
        inherited = _apply(inherited, o)
    _bounds(inherited, at, template.get("workspace"))
    return inherited


def source_refs(items: list[dict[str, Any]]) -> list[tuple[str, str]]:
    """(source revision, path) of each file binding among `items`."""
    return [(r["source"], r["path"]) for r in items if "source" in r]
