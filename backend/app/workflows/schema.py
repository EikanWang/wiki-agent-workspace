"""The closed JSON Schemas of the portable formats (schemas/*.json, shipped with the editor and the CLI) and a small
checker for the subset of JSON Schema 2020-12 they use ($ref into $defs, type, const, enum, pattern, minimum, maximum,
properties, required, additionalProperties, propertyNames, minProperties, items, minItems, uniqueItems, oneOf).

The schemas fix the structure of a file; `definition.validate` then checks it against its registry release (handlers,
roles and Skills, field types, grants and the graph invariants).
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

SCHEMAS_DIR = Path(__file__).resolve().parent / "schemas"
NAMES = ("workflow-schema-1", "workflow-schema-2", "layout", "project")
_TYPES = {"object": dict, "array": list, "string": str, "boolean": bool, "null": type(None)}


@lru_cache(maxsize=None)
def load(name: str) -> dict[str, Any]:
    if name not in NAMES:
        raise KeyError(name)
    return json.loads((SCHEMAS_DIR / f"{name}.json").read_text("utf-8"))


def for_definition(d: Any) -> str:
    return "workflow-schema-1" if isinstance(d, dict) and d.get("schemaVersion") == 1 else "workflow-schema-2"


def _is(v: Any, t: str) -> bool:
    if t == "integer":
        return isinstance(v, int) and not isinstance(v, bool)
    if t == "number":
        return isinstance(v, (int, float)) and not isinstance(v, bool)
    return isinstance(v, _TYPES[t])


def check(instance: Any, name: str) -> list[dict[str, str]]:
    """The schema violations of `instance` ([{"path", "message"}], dot paths as the validator reports them)."""
    root = load(name)
    out: list[dict[str, str]] = []

    def resolve(s: dict[str, Any]) -> dict[str, Any]:
        while "$ref" in s:
            ref = s["$ref"]
            assert ref.startswith("#/$defs/"), ref
            s = root["$defs"][ref[8:]]
        return s

    def walk(v: Any, s: dict[str, Any], path: str, errs: list[dict[str, str]]) -> None:
        s = resolve(s)

        def err(msg: str, at: str = path) -> None:
            errs.append({"path": at, "message": msg})
        if "oneOf" in s:
            branches = [resolve(b) for b in s["oneOf"]]
            # a branch whose `kind` (or single required key) matches decides the error report
            kind = v.get("kind") if isinstance(v, dict) else None
            keyed = [b for b in branches if (b.get("properties", {}).get("kind", {}).get("const")) == kind] if kind else []
            if not keyed and isinstance(v, dict) and len(v) == 1:
                keyed = [b for b in branches if b.get("required") == list(v)]
            if keyed:
                walk(v, keyed[0], path, errs)
            else:
                ok = 0
                for b in branches:
                    e: list[dict[str, str]] = []
                    walk(v, b, path, e)
                    ok += not e
                if ok != 1:
                    kinds = [b.get("properties", {}).get("kind", {}).get("const") for b in branches]
                    err("must be one of: " + (", ".join(f"kind {k}" for k in kinds if k) if any(kinds) else
                                              " | ".join("{" + ", ".join(b.get("required", [])) + "}" for b in branches)))
            return
        if "const" in s and v != s["const"]:
            return err(f"must be {s['const']!r}")
        if "enum" in s and v not in s["enum"]:
            return err(f"must be one of {s['enum']}")
        t = s.get("type")
        if t is not None:
            ts = t if isinstance(t, list) else [t]
            if not any(_is(v, x) for x in ts):
                return err(f"must be {' or '.join(ts)}")
        if isinstance(v, str) and "pattern" in s and not re.search(s["pattern"], v):
            err(f"{v!r} does not match {s['pattern']}")
        if _is(v, "number"):
            if "minimum" in s and v < s["minimum"]:
                err(f"must be at least {s['minimum']}")
            if "maximum" in s and v > s["maximum"]:
                err(f"must be at most {s['maximum']}")
        if isinstance(v, dict):
            props = s.get("properties", {})
            for k in s.get("required", []):
                if k not in v:
                    err(f"{k!r} is required", f"{path}.{k}" if path else k)
            if "minProperties" in s and len(v) < s["minProperties"]:
                err(f"needs at least {s['minProperties']} entr{'y' if s['minProperties'] == 1 else 'ies'}")
            for k, x in v.items():
                at = f"{path}.{k}" if path else k
                if "propertyNames" in s:
                    e: list[dict[str, str]] = []
                    walk(k, s["propertyNames"], at, e)
                    if e:
                        err(f"key {k!r}: {e[0]['message']}", at)
                        continue
                if k in props:
                    walk(x, props[k], at, errs)
                elif s.get("additionalProperties") is False:
                    err(f"unknown field {k!r}", at)
                elif isinstance(s.get("additionalProperties"), dict):
                    walk(x, s["additionalProperties"], at, errs)
        if isinstance(v, list):
            if "minItems" in s and len(v) < s["minItems"]:
                err(f"needs at least {s['minItems']} item(s)")
            if s.get("uniqueItems") and len({json.dumps(x, sort_keys=True) for x in v}) != len(v):
                err("items must be unique")
            if "items" in s:
                for i, x in enumerate(v):
                    walk(x, s["items"], f"{path}.{i}", errs)

    walk(instance, root, "", out)
    return out
