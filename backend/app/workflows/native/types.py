"""Typed data for native (schema 3 / 4) workflows: the compiled type format of a native registry release, the value
checker and the translator of the fixture registry metadata into that format.

A compiled type is plain JSON:

    {"kind": "scalar", "base": "positiveInteger" | "integer" | "finiteNumber" | "string" | "boolean", "unit"?: "µs"}
    {"kind": "enum", "values": ["GB/s", "%"]}
    {"kind": "record", "revision"?: 1, "fields": [{"id", "label"?, "type", "required", "nullable", "visibility",
                                                     "unit"?}]}
    {"kind": "collection", "item": <type>, "key": "id"}      (rows are bound by key, never by position)
    {"kind": "list", "item": <type>}                         (an ordered list)
    {"kind": "map", "value": <type>}                         (dynamic keys only inside a declared map field)
    {"kind": "document", "mediaType": "text/markdown"}       (value {"mediaType", "text"}: data, never rendered)
    {"kind": "artifact"}                                     (value {"ref", "version", "sha256"?}: an immutable reference)
    {"ref": "Counter"}                                       (a named type of the same release)

Any type may carry `"visibility": "reviewer"`: the whole value is then restricted (its restricted path is ""). A
restricted path is dotted, with `[]` for the items of a collection or list and `{}` for the values of a map
(`counters[].secret`).

Any type may also carry `"nullable": true`: an explicit null is then a value of it (a present value, distinct from an
absent one); without it a null is refused, as before.

Absence, null, false and zero are distinct: a required field may not be absent, null needs `nullable`, and there is no
implicit conversion between strings, Booleans and numbers (an integer type refuses 70.0). Diagnostics name the path and
the kind of the offending value, never the value itself (it may be restricted).
"""

from __future__ import annotations

import copy
import json
import math
import re
from typing import Any

BASES = ("positiveInteger", "integer", "finiteNumber", "string", "boolean")
VISIBILITY = ("public", "reviewer")
RESTRICTED = "reviewer"
# Descriptions the fixture metadata uses for its scalar and list types, and their exact meaning (no guessing: an
# unknown description is a translation error).
DESCRIPTIONS: dict[str, dict[str, Any]] = {
    "positive integer microseconds": {"kind": "scalar", "base": "positiveInteger", "unit": "µs"},
    "signed integer microseconds": {"kind": "scalar", "base": "integer", "unit": "µs"},
    "ordered list of counter IDs": {"kind": "list", "item": {"kind": "scalar", "base": "string"}},
}
# Types every native release has (the engine's own vocabulary).
BUILTIN: dict[str, dict[str, Any]] = {
    "Boolean": {"kind": "scalar", "base": "boolean"},
    "RunStatus": {"kind": "enum", "values": ["completed", "partial", "blocked", "failed"]},
    # the host's record for a node without a public payload, and the arm names a Fork opens / a Join completes
    "Completion": {"kind": "record", "fields": [
        {"id": "node", "type": {"kind": "scalar", "base": "string"}, "required": True, "nullable": False, "visibility": "public"},
        {"id": "outcome", "type": {"kind": "scalar", "base": "string"}, "required": True, "nullable": False,
         "visibility": "public"}]},
    "ArmList": {"kind": "list", "item": {"kind": "scalar", "base": "string"}},
}
MAX_EXACT = 2 ** 53  # an integer beyond it is not exact in JSON (and overflows a float)
SHA_RE = re.compile(r"[0-9a-f]{64}")
PLACEHOLDER_KEYS = {"restricted"}


class TranslationError(ValueError):
    def __init__(self, path: str, message: str):
        super().__init__(f"{path}: {message}")
        self.path = path


def diag(path: str, code: str, message: str) -> dict[str, str]:
    return {"path": path, "code": code, "message": message}


# --------------------------------------------------------------------------- resolution
def resolve(t: Any, types: dict[str, Any]) -> dict[str, Any]:
    """A type with its named reference followed (one level at a time, so recursion stays explicit)."""
    seen = set()
    while isinstance(t, dict) and "ref" in t:
        name = t["ref"]
        if name in seen or name not in types:
            raise KeyError(name)
        seen.add(name)
        t = types[name]
    return t


def field_of(t: dict[str, Any], fid: str) -> dict[str, Any] | None:
    return next((f for f in t.get("fields") or [] if f["id"] == fid), None)


def type_label(t: Any) -> str:
    if isinstance(t, dict) and "ref" in t:
        return t["ref"]
    if not isinstance(t, dict):
        return "?"
    k = t.get("kind")
    if k == "scalar":
        return t["base"] + (f" ({t['unit']})" if t.get("unit") else "")
    if k == "enum":
        return "one of " + ", ".join(t["values"])
    if k in ("collection", "list"):
        return f"{k} of {type_label(t['item'])}"
    if k == "map":
        return f"map of {type_label(t['value'])}"
    return k or "?"


# --------------------------------------------------------------------------- checking
def check(value: Any, t: Any, types: dict[str, Any], path: str = "") -> list[dict[str, str]]:
    """Every problem of `value` against `t` (empty: valid). Each diagnostic has a path, a code and a message."""
    out: list[dict[str, str]] = []
    _check(value, t, types, path, out)
    return out


def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _check(v: Any, t: Any, types: dict[str, Any], path: str, out: list[dict[str, str]]) -> None:
    try:
        r = resolve(t, types)
    except KeyError as exc:
        out.append(diag(path, "unknown_type", f"the type {exc.args[0]!r} is not in the release"))
        return
    if v is None and r.get("nullable") is True:
        return
    k = r.get("kind")
    where = path or "value"
    if k == "scalar":
        base = r["base"]
        if base == "boolean":
            if not isinstance(v, bool):
                out.append(diag(path, "type_mismatch", f"{where} must be a Boolean (true or false), not {_kind(v)}"))
        elif base == "string":
            if not isinstance(v, str):
                out.append(diag(path, "type_mismatch", f"{where} must be a string, not {_kind(v)}"))
        elif not _is_num(v):
            out.append(diag(path, "type_mismatch", f"{where} must be a number ({base}), not {_kind(v)}"))
        elif isinstance(v, float) and not math.isfinite(v):
            out.append(diag(path, "nonfinite", f"{where} must be finite"))
        elif isinstance(v, int) and abs(v) > MAX_EXACT:
            out.append(diag(path, "out_of_range", f"{where} is beyond ±2^53 (not an exact JSON number)"))
        elif base in ("positiveInteger", "integer") and not isinstance(v, int):
            out.append(diag(path, "type_mismatch", f"{where} must be an integer, not a fractional number (no implicit "
                                                   f"conversion: write 70, not 70.0)"))
        elif base == "positiveInteger" and v <= 0:
            out.append(diag(path, "below_minimum", f"{where} must be a positive integer"))
    elif k == "enum":
        if not isinstance(v, str) or v not in r["values"]:
            out.append(diag(path, "not_allowed_value", f"{where} must be one of {', '.join(r['values'])}"))
    elif k == "record":
        if not isinstance(v, dict):
            out.append(diag(path, "type_mismatch", f"{where} must be an object, not {_kind(v)}"))
            return
        fields = {f["id"]: f for f in r.get("fields") or []}
        for key in v:
            if key not in fields:
                out.append(diag(_join(path, key), "unknown_field",
                                f"{key!r} is not a field of {type_label(t)} (a new field is a new type revision)"))
        for fid, f in fields.items():
            p = _join(path, fid)
            if fid not in v:
                if f.get("required"):
                    out.append(diag(p, "missing_required", f"the required field {fid!r} is absent"))
                continue
            if v[fid] is None:
                if not f.get("nullable"):
                    out.append(diag(p, "null_not_allowed", f"{fid!r} is not nullable"))
                continue
            _check(v[fid], f["type"], types, p, out)
    elif k == "collection":
        if not isinstance(v, list):
            out.append(diag(path, "type_mismatch", f"{where} must be a list of rows, not {_kind(v)}"))
            return
        key = r["key"]
        shown = _key_shown(r, types)
        seen: dict[str, int] = {}
        for i, row in enumerate(v):
            kv = row.get(key) if isinstance(row, dict) else None
            scalar = isinstance(kv, (str, int, float)) and not isinstance(kv, bool)
            p = f"{path}[{key}={kv}]" if scalar and shown and isinstance(kv, str) else f"{path}[{i}]"
            _check(row, r["item"], types, p, out)
            if scalar:
                ck = json.dumps(kv)
                if ck in seen:
                    out.append(diag(p, "duplicate_key", f"the {key} of row {i + 1} is already the {key} of row "
                                                        f"{seen[ck] + 1} (rows are bound by {key})"))
                else:
                    seen[ck] = i
    elif k == "list":
        if not isinstance(v, list):
            out.append(diag(path, "type_mismatch", f"{where} must be a list, not {_kind(v)}"))
            return
        for i, x in enumerate(v):
            _check(x, r["item"], types, f"{path}[{i}]", out)
    elif k == "map":
        if not isinstance(v, dict):
            out.append(diag(path, "type_mismatch", f"{where} must be an object of keys, not {_kind(v)}"))
            return
        for key, x in v.items():
            _check(x, r["value"], types, f"{path}{{{key}}}", out)
    elif k == "document":
        if not isinstance(v, dict) or set(v) != {"mediaType", "text"} or not isinstance(v.get("text"), str):
            out.append(diag(path, "type_mismatch", f"{where} must be a document {{mediaType, text}}"))
        elif v["mediaType"] != r["mediaType"]:
            out.append(diag(path, "not_allowed_value", f"{where} must be {r['mediaType']}"))
    elif k == "artifact":
        if (not isinstance(v, dict) or not isinstance(v.get("ref"), str) or not v.get("ref")
                or not isinstance(v.get("version"), int) or isinstance(v.get("version"), bool) or v["version"] < 1
                or set(v) - {"ref", "version", "sha256", "size"}):
            out.append(diag(path, "invalid_artifact", f"{where} must be an artifact reference {{ref, version}}"))
        elif "sha256" in v and not (isinstance(v["sha256"], str) and SHA_RE.fullmatch(v["sha256"])):
            out.append(diag(path, "invalid_artifact", f"{where}.sha256 must be 64 lower-case hexadecimal digits"))
        elif "size" in v and not (isinstance(v["size"], int) and not isinstance(v["size"], bool) and v["size"] >= 0):
            out.append(diag(path, "invalid_artifact", f"{where}.size must be a whole number of bytes"))
    else:
        out.append(diag(path, "unknown_type", f"{where} has an unknown type kind {k!r}"))


def _join(path: str, key: str) -> str:
    return f"{path}.{key}" if path else key


def _kind(v: Any) -> str:
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "a Boolean"
    if _is_num(v):
        return "a number"
    if isinstance(v, str):
        return "a string"
    if isinstance(v, list):
        return "a list"
    return "an object"


# --------------------------------------------------------------------------- visibility
def _key_shown(r: dict[str, Any], types: dict[str, Any]) -> bool:
    """Whether a collection's row key may appear in a diagnostic path (its key field is public)."""
    try:
        item = resolve(r["item"], types)
    except KeyError:
        return False
    f = field_of(item, r["key"]) if item.get("kind") == "record" else None
    return f is not None and f.get("visibility", "public") == "public" and item.get("visibility", "public") == "public"


def restricted_paths(t: Any, types: dict[str, Any], path: str = "", _seen: tuple[str, ...] = ()) -> list[str]:
    """The paths of `t` only a reviewer may see ("" : the whole value; `[]` items, `{}` map values). A type that
    cannot be resolved is restricted as a whole (fail closed)."""
    names = _seen
    while isinstance(t, dict) and "ref" in t:
        if t["ref"] in names or t["ref"] not in types:
            return [path]
        names += (t["ref"],)
        if types[t["ref"]].get("visibility", "public") != "public":
            return [path]
        t = types[t["ref"]]
    if not isinstance(t, dict) or t.get("visibility", "public") != "public":
        return [path]
    k = t.get("kind")
    out: list[str] = []
    if k == "record":
        for f in t.get("fields") or []:
            p = _join(path, f["id"])
            if f.get("visibility", "public") != "public":
                out.append(p)
            else:
                out.extend(restricted_paths(f["type"], types, p, names))
    elif k in ("collection", "list"):
        out.extend(restricted_paths(t["item"], types, path + "[]", names))
    elif k == "map":
        out.extend(restricted_paths(t["value"], types, path + "{}", names))
    elif k not in ("scalar", "enum", "document", "artifact"):
        return [path]
    return out


def normalize_path(path: str) -> str:
    """A diagnostic path as a restricted-path pattern (`counters[id=x].value` → `counters[].value`)."""
    return re.sub(r"\{[^}]*\}", "{}", re.sub(r"\[[^\]]*\]", "[]", path))


def under(path: str, patterns: list[str]) -> bool:
    """Whether the diagnostic `path` lies at or below one of the restricted `patterns`."""
    n = normalize_path(path)
    return any(p == "" or n == p or n.startswith(p + ".") or n.startswith(p + "[") or n.startswith(p + "{") for p in patterns)


def placeholder(visibility: str = RESTRICTED) -> dict[str, str]:
    return {"restricted": visibility}


def is_placeholder(v: Any) -> bool:
    return isinstance(v, dict) and set(v) == PLACEHOLDER_KEYS and v["restricted"] in VISIBILITY


def redact(value: Any, t: Any, types: dict[str, Any], viewer: str) -> Any:
    """`value` as `viewer` may see it: everything at a restricted path is replaced by a placeholder. What the type
    does not describe (an unknown type, a field it does not declare) is withheld too."""
    if viewer == RESTRICTED:
        return value
    return _redact(value, t, types, ())


def _redact(value: Any, t: Any, types: dict[str, Any], seen: tuple[str, ...]) -> Any:
    while isinstance(t, dict) and "ref" in t:
        if t["ref"] in seen or t["ref"] not in types:
            return placeholder()
        seen += (t["ref"],)
        t = types[t["ref"]]
    if not isinstance(t, dict) or t.get("visibility", "public") != "public":
        return placeholder(t.get("visibility", RESTRICTED) if isinstance(t, dict) and t.get("visibility") in VISIBILITY else RESTRICTED)
    k = t.get("kind")
    if k == "record":
        if not isinstance(value, dict):
            return None if value is None else placeholder()
        out = {}
        for key, x in value.items():
            f = field_of(t, key)
            if f is None or f.get("visibility", "public") != "public":
                out[key] = placeholder(f["visibility"] if f is not None else RESTRICTED)
            else:
                out[key] = None if x is None else _redact(x, f["type"], types, seen)
        return out
    if k in ("collection", "list"):
        return [_redact(x, t["item"], types, seen) for x in value] if isinstance(value, list) else placeholder()
    if k == "map":
        return {key: _redact(x, t["value"], types, seen) for key, x in value.items()} if isinstance(value, dict) else placeholder()
    if k in ("scalar", "enum"):
        return value if value is None or isinstance(value, (bool, int, float, str)) else placeholder()
    if k in ("document", "artifact"):
        return value
    return placeholder()


def unredact(value: Any, base: Any, t: Any, types: dict[str, Any]) -> Any:
    """An author's edited value with every restricted path taken from the base version (they cannot see it, so they
    can neither change nor drop it): a restricted field is copied from `base` whether the edit holds its placeholder,
    another value or nothing, and is absent when the base has none. Collection rows are matched by key, list items by
    position and map values by key. A `{"restricted": …}` object anywhere else is ordinary data."""
    return _unredact(value, base, t, types, ())


_ABSENT = object()


def _unredact(value: Any, base: Any, t: Any, types: dict[str, Any], seen: tuple[str, ...]) -> Any:
    while isinstance(t, dict) and "ref" in t:
        if t["ref"] in seen or t["ref"] not in types:
            return copy.deepcopy(base)
        seen += (t["ref"],)
        t = types[t["ref"]]
    if not isinstance(t, dict) or t.get("visibility", "public") != "public":
        return copy.deepcopy(base)
    k = t.get("kind")
    if k == "record" and isinstance(value, dict):
        b = base if isinstance(base, dict) else {}
        out = {}
        for key, x in value.items():
            f = field_of(t, key)
            if f is None:
                out[key] = x  # an undeclared field: the type check reports it
            elif f.get("visibility", "public") != "public":
                continue
            else:
                out[key] = x if x is None else _unredact(x, b.get(key), f["type"], types, seen)
        for f in t.get("fields") or []:
            if f.get("visibility", "public") != "public" and f["id"] in b:
                out[f["id"]] = copy.deepcopy(b[f["id"]])
        return out
    if k == "collection" and isinstance(value, list):
        key = t["key"]
        rows = {json.dumps(r.get(key), sort_keys=True): r for r in base if isinstance(r, dict)} if isinstance(base, list) else {}
        return [_unredact(x, rows.get(json.dumps(x.get(key), sort_keys=True)) if isinstance(x, dict) else None,
                          t["item"], types, seen) for x in value]
    if k == "list" and isinstance(value, list):
        b = base if isinstance(base, list) else []
        return [_unredact(x, b[i] if i < len(b) else None, t["item"], types, seen) for i, x in enumerate(value)]
    if k == "map" and isinstance(value, dict):
        b = base if isinstance(base, dict) else {}
        return {key: _unredact(x, b.get(key), t["value"], types, seen) for key, x in value.items()}
    return value


def get_path(v: Any, pattern: str) -> list[Any]:
    """Every value of `v` at the restricted-path `pattern` (absent ones are skipped)."""
    todo = [v]
    for part in re.findall(r"[^.\[\]{}]+|\[\]|\{\}", pattern):
        nxt: list[Any] = []
        for x in todo:
            if part == "[]":
                nxt += x if isinstance(x, list) else []
            elif part == "{}":
                nxt += list(x.values()) if isinstance(x, dict) else []
            elif isinstance(x, dict) and part in x:
                nxt.append(x[part])
        todo = nxt
    return todo


# --------------------------------------------------------------------------- the fixture metadata translator
def translate(meta_types: Any) -> dict[str, dict[str, Any]]:
    """The `types` of a fixture registry file as compiled types (TranslationError names the offending path)."""
    if not isinstance(meta_types, dict):
        raise TranslationError("types", "must be an object of named types")
    out: dict[str, dict[str, Any]] = {}
    views: dict[str, dict[str, Any]] = {}
    for name, spec in meta_types.items():
        p = f"types.{name}"
        if isinstance(spec, str):
            if spec not in DESCRIPTIONS:
                raise TranslationError(p, f"the description {spec!r} has no exact type (known: {', '.join(DESCRIPTIONS)})")
            out[name] = copy.deepcopy(DESCRIPTIONS[spec])
        elif isinstance(spec, dict) and isinstance(spec.get("fields"), list) and all(isinstance(f, dict) for f in spec["fields"]):
            out[name] = _record(spec, p)
        elif isinstance(spec, dict) and isinstance(spec.get("fields"), list):
            views[name] = spec  # a view: fields of another record, resolved below
        elif isinstance(spec, dict) and isinstance(spec.get("required"), list):
            out[name] = _short_record(spec, p)
        else:
            raise TranslationError(p, "is not a type this host can translate")
    for name, spec in views.items():
        out[name] = _view(name, spec, out)
    for name, t in BUILTIN.items():
        out.setdefault(name, copy.deepcopy(t))
    return out


def _field_type(f: dict[str, Any], p: str) -> dict[str, Any]:
    t = f.get("type")
    if t in BASES:
        r: dict[str, Any] = {"kind": "scalar", "base": t}
        if f.get("unit"):
            r["unit"] = f["unit"]
        return r
    if t == "collection":
        if not f.get("item") or not f.get("key"):
            raise TranslationError(p, "a collection needs item and key")
        return {"kind": "collection", "item": {"ref": f["item"]}, "key": f["key"]}
    if t == "map":
        vt = f.get("valueType")
        if vt not in BASES:
            raise TranslationError(p, f"a map needs a scalar valueType, not {vt!r}")
        return {"kind": "map", "value": {"kind": "scalar", "base": vt}}
    if t == "document":
        if not isinstance(f.get("mediaType"), str):
            raise TranslationError(p, "a document needs its mediaType")
        return {"kind": "document", "mediaType": f["mediaType"]}
    if t == "artifact":
        return {"kind": "artifact"}
    raise TranslationError(p, f"unknown field type {t!r}")


def _record(spec: dict[str, Any], p: str) -> dict[str, Any]:
    allowed = {"revision", "fields"}
    if set(spec) - allowed:
        raise TranslationError(p, f"unknown keys {sorted(set(spec) - allowed)}")
    fields = []
    seen = set()
    for i, f in enumerate(spec["fields"]):
        fp = f"{p}.fields[{i}]"
        extra = set(f) - {"id", "label", "type", "unit", "required", "item", "key", "valueType", "mediaType", "visibility"}
        if extra:
            raise TranslationError(fp, f"unknown keys {sorted(extra)}")
        if not isinstance(f.get("id"), str) or f["id"] in seen:
            raise TranslationError(fp, "a field needs a unique id")
        seen.add(f["id"])
        vis = f.get("visibility", "public")
        if vis not in VISIBILITY:
            raise TranslationError(fp, f"unknown visibility {vis!r}")
        e: dict[str, Any] = {"id": f["id"], "type": _field_type(f, fp), "required": bool(f.get("required")),
                             "nullable": False, "visibility": vis}
        if f.get("label"):
            e["label"] = f["label"]
        fields.append(e)
    out: dict[str, Any] = {"kind": "record", "fields": fields}
    if "revision" in spec:
        out["revision"] = spec["revision"]
    return out


def _short_record(spec: dict[str, Any], p: str) -> dict[str, Any]:
    req = spec["required"]
    fields = []
    for k, v in spec.items():
        if k == "required":
            continue
        fp = f"{p}.{k}"
        if isinstance(v, list) and all(isinstance(x, str) for x in v):
            t: dict[str, Any] = {"kind": "enum", "values": list(v)}
        elif v in BASES:
            t = {"kind": "scalar", "base": v}
        elif isinstance(v, str) and v in DESCRIPTIONS:
            t = copy.deepcopy(DESCRIPTIONS[v])
        else:
            raise TranslationError(fp, f"{v!r} has no exact type")
        fields.append({"id": k, "type": t, "required": k in req, "nullable": False, "visibility": "public"})
    missing = [r for r in req if r not in spec]
    if missing:
        raise TranslationError(p, f"required fields without a type: {missing}")
    return {"kind": "record", "fields": fields}


def _view(name: str, spec: dict[str, Any], types: dict[str, dict[str, Any]]) -> dict[str, Any]:
    p = f"types.{name}"
    names = spec["fields"]
    owners = [t for t in types.values() if t.get("kind") == "record" and t.get("revision") is not None
              and all(field_of(t, f) is not None for f in names)]
    if len(owners) != 1:
        raise TranslationError(p, f"the fields {names} must belong to exactly one record type ({len(owners)} found)")
    src = owners[0]
    req = spec.get("required") or []
    fields = []
    for f in names:
        sf = copy.deepcopy(field_of(src, f))
        assert sf is not None
        sf["required"] = f in req
        fields.append(sf)
    return {"kind": "record", "fields": fields}
